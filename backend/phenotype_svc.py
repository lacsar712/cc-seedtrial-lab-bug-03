"""性状记载。

修包甲（关季态反转误放性状）：关季真态核验与正式性状写入处于同一
BEGIN IMMEDIATE 事务，并先占「关季性状互斥」占位键 season_trait:{id}。
关季则事务失败回滚，phenotype_records 正式记载零增；落败会话仅留
「争用失败」审计痕。不设独立影子匣（禁双轨）。
"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher, require_user
from db import (
    acquire_season_trait_lock,
    begin_immediate,
    connect,
    now_iso,
    release_season_trait_lock,
    season_trait_lock_key,
    write_audit,
)
from models import phenotype_plausible

router = APIRouter(tags=["phenotype"])


class PhenotypeIn(BaseModel):
    plot_id: int
    trait_code: str
    value_num: float
    note: str = ""


class PhenotypeBatchIn(BaseModel):
    plot_id: int
    readings: list[dict] = Field(min_length=1)


def _record_contention(conn, user: str, season_id: int, gate: str, reason: str) -> None:
    write_audit(
        conn, user, "争用失败", season_trait_lock_key(season_id),
        {"gate": gate, "reason": reason},
    )


def _record_closed_reject(conn, user: str, season_id: int, payload: dict) -> None:
    """关季拒记痕：落败会话只留痕，正式误放栏不落。"""
    write_audit(conn, user, "关季拒记性状", season_trait_lock_key(season_id), payload)


def _locked_season_for_write(conn, plot_id: int):
    """同事务内取小区与关季真态；调用方须已 BEGIN IMMEDIATE。"""
    plot = conn.execute("SELECT * FROM field_plots WHERE id=?", (plot_id,)).fetchone()
    if not plot:
        return None, None
    season = conn.execute(
        "SELECT * FROM trial_seasons WHERE id=?", (plot["season_id"],)
    ).fetchone()
    return plot, season


@router.get("/api/traits")
def list_traits(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute("SELECT * FROM trait_defs ORDER BY id").fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/phenotypes")
def list_phenotypes(authorization: AuthHeader, season_id: int | None = None, plot_id: int | None = None):
    require_user(authorization)
    with connect() as conn:
        if plot_id:
            rows = conn.execute(
                """SELECT pr.*, fp.plot_code FROM phenotype_records pr
                   JOIN field_plots fp ON fp.id=pr.plot_id
                   WHERE pr.plot_id=? ORDER BY pr.id DESC""",
                (plot_id,),
            ).fetchall()
        elif season_id:
            rows = conn.execute(
                """SELECT pr.*, fp.plot_code FROM phenotype_records pr
                   JOIN field_plots fp ON fp.id=pr.plot_id
                   WHERE fp.season_id=? ORDER BY pr.id DESC LIMIT 400""",
                (season_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT pr.*, fp.plot_code FROM phenotype_records pr
                   JOIN field_plots fp ON fp.id=pr.plot_id
                   ORDER BY pr.id DESC LIMIT 200"""
            ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/phenotypes")
def record_phenotype(body: PhenotypeIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    if not phenotype_plausible(body.trait_code, body.value_num):
        raise HTTPException(400, "性状数值超出合理区间")
    conn = connect()
    try:
        begin_immediate(conn)  # 立即持库写锁，核验与写入之间无并发缝
        plot, season = _locked_season_for_write(conn, body.plot_id)
        if not plot:
            conn.rollback()
            raise HTTPException(404, "小区不存在")
        trait = conn.execute(
            "SELECT id FROM trait_defs WHERE code=?", (body.trait_code,)
        ).fetchone()
        if not trait:
            conn.rollback()
            raise HTTPException(404, "性状未定义")
        # 修包甲：关季真态核验与正式写入同一事务，关季即整笔失败
        if season is None or season["status"] != "open":
            _record_closed_reject(
                conn, user, plot["season_id"],
                {"plot_id": body.plot_id, "trait_code": body.trait_code,
                 "v": body.value_num, "season_status": season["status"] if season else None},
            )
            # 落败写口同样在互斥占位键上留争用痕，正式误放栏不落
            _record_contention(conn, user, plot["season_id"], "record_phenotype", "season_closed")
            conn.commit()  # 留痕落库，正式性状 INSERT 从未发生
            raise HTTPException(409, "试验季已关闭，禁止性状记载")
        try:
            acquire_season_trait_lock(conn, plot["season_id"], user)
        except sqlite3.IntegrityError:
            # 关季闸正持锁：落败写口只留争用痕，正式误放栏禁落
            _record_contention(conn, user, plot["season_id"], "record_phenotype", "关季闸持锁")
            conn.commit()
            raise HTTPException(409, "关季性状互斥：试验季正在关闸，记载被拒")
        cur = conn.execute(
            """INSERT INTO phenotype_records(plot_id,trait_code,value_num,observer,observed_at,note)
               VALUES (?,?,?,?,?,?)""",
            (body.plot_id, body.trait_code, body.value_num, user, now_iso(), body.note),
        )
        write_audit(
            conn, user, "性状记载", body.trait_code,
            {"plot_id": body.plot_id, "v": body.value_num},
        )
        release_season_trait_lock(conn, plot["season_id"])
        conn.commit()
    except sqlite3.OperationalError as e:
        conn.rollback()
        raise HTTPException(409, "关季性状互斥争用繁忙，请重试") from e
    finally:
        conn.close()
    return {"id": cur.lastrowid}


@router.post("/api/phenotypes/batch")
def batch_phenotype(body: PhenotypeBatchIn, authorization: AuthHeader):
    """批量写口同受关季闸保护：任一前置不过，整笔零落。"""
    user = require_dispatcher(authorization)
    for rd in body.readings:
        if not phenotype_plausible(rd.get("trait_code"), float(rd.get("value_num"))):
            raise HTTPException(400, f"性状 {rd.get('trait_code')} 数值不合理")
    conn = connect()
    try:
        begin_immediate(conn)
        plot, season = _locked_season_for_write(conn, body.plot_id)
        if not plot:
            conn.rollback()
            raise HTTPException(404, "小区不存在")
        if season is None or season["status"] != "open":
            _record_closed_reject(
                conn, user, plot["season_id"],
                {"plot_id": body.plot_id, "batch": len(body.readings),
                 "season_status": season["status"] if season else None},
            )
            _record_contention(conn, user, plot["season_id"], "batch_phenotype", "season_closed")
            conn.commit()
            raise HTTPException(409, "试验季已关闭，禁止批量性状记载")
        try:
            acquire_season_trait_lock(conn, plot["season_id"], user)
        except sqlite3.IntegrityError:
            _record_contention(conn, user, plot["season_id"], "batch_phenotype", "关季闸持锁")
            conn.commit()
            raise HTTPException(409, "关季性状互斥：试验季正在关闸，批量记载被拒")
        ids = []
        for rd in body.readings:
            tc = rd.get("trait_code")
            vn = float(rd.get("value_num"))
            cur = conn.execute(
                """INSERT INTO phenotype_records(plot_id,trait_code,value_num,observer,observed_at,note)
                   VALUES (?,?,?,?,?,?)""",
                (body.plot_id, tc, vn, user, now_iso(), rd.get("note") or ""),
            )
            ids.append(cur.lastrowid)
        write_audit(conn, user, "批量性状记载", f"plot:{body.plot_id}", {"n": len(ids)})
        release_season_trait_lock(conn, plot["season_id"])
        conn.commit()
    except sqlite3.OperationalError as e:
        conn.rollback()
        raise HTTPException(409, "关季性状互斥争用繁忙，请重试") from e
    finally:
        conn.close()
    return {"ids": ids}


@router.get("/api/phenotypes/aggregate/{season_id}/{variety_id}")
def aggregate_variety(season_id: int, variety_id: int, authorization: AuthHeader):
    """按品种聚合各性状均值，供 DUS 参考。"""
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT pr.trait_code, AVG(pr.value_num) avg_v, COUNT(*) n,
                      MIN(pr.value_num) min_v, MAX(pr.value_num) max_v
               FROM phenotype_records pr
               JOIN field_plots fp ON fp.id=pr.plot_id
               JOIN trial_entries te ON te.id=fp.entry_id
               WHERE fp.season_id=? AND te.variety_id=?
               GROUP BY pr.trait_code""",
            (season_id, variety_id),
        ).fetchall()
    return {"items": [dict(r) for r in rows]}
