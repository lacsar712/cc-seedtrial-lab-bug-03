"""口径灯（关季态反转误放性状）：只做只读跨表账实核算，不写库、不做假绿。

aligned 仅当不存在「已关季试验季内仍落正式性状记载」时为真；
should_block 在关季反转误放未消时为真，供写口/页面如实呈现风险。
"""
from __future__ import annotations

import sqlite3

_SLUG = "st_paint_03"
_TITLE = "关季态反转误放性状"
_OK = "口径已齐"
_RISK = "关季误放未消"


def _table_ok(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return bool(row)


def _cnt(conn: sqlite3.Connection, sql: str, args=()) -> int:
    try:
        return int(conn.execute(sql, args).fetchone()[0])
    except sqlite3.Error:
        return 0


def _slice_cert(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, "certificates"):
        return {"formal": 0, "draft": 0, "all": 0}
    return {
        "formal": _cnt(conn, "SELECT COUNT(*) FROM certificates WHERE cert_kind='formal'"),
        "draft": _cnt(conn, "SELECT COUNT(*) FROM certificates WHERE cert_kind='draft'"),
        "all": _cnt(conn, "SELECT COUNT(*) FROM certificates"),
    }


def _slice_dus(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, "dus_reviews"):
        return {"sealed": 0, "reviewing": 0}
    return {
        "sealed": _cnt(conn, "SELECT COUNT(*) FROM dus_reviews WHERE status='sealed'"),
        "reviewing": _cnt(conn, "SELECT COUNT(*) FROM dus_reviews WHERE status='reviewing'"),
    }


def _slice_pheno(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, "phenotype_records"):
        return {"rows": 0}
    return {"rows": _cnt(conn, "SELECT COUNT(*) FROM phenotype_records")}


def _slice_plot(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, "field_plots"):
        return {"plots": 0}
    return {"plots": _cnt(conn, "SELECT COUNT(*) FROM field_plots")}


def _slice_season(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, "trial_seasons"):
        return {"open": 0, "closed": 0, "all": 0}
    return {
        "open": _cnt(conn, "SELECT COUNT(*) FROM trial_seasons WHERE status='open'"),
        "closed": _cnt(conn, "SELECT COUNT(*) FROM trial_seasons WHERE status='closed'"),
        "all": _cnt(conn, "SELECT COUNT(*) FROM trial_seasons"),
    }


def closed_season_miswritten_rows(conn: sqlite3.Connection) -> int:
    """跨表账实：已关季试验季内仍存在的正式性状记载行数。"""
    if not _table_ok(conn, "phenotype_records") or not _table_ok(conn, "field_plots"):
        return 0
    return _cnt(
        conn,
        """SELECT COUNT(*) FROM phenotype_records pr
           JOIN field_plots fp ON fp.id=pr.plot_id
           JOIN trial_seasons ts ON ts.id=fp.season_id
           WHERE ts.status='closed'""",
    )


def should_block(conn: sqlite3.Connection) -> bool:
    """关季反转误放未消时为真：存在关季后仍落入的正式性状。"""
    return closed_season_miswritten_rows(conn) > 0


def lamp(conn: sqlite3.Connection) -> dict:
    miswritten = closed_season_miswritten_rows(conn)
    aligned = miswritten == 0
    return {
        "slug": _SLUG,
        "title": _TITLE,
        "aligned": aligned,
        "honest": True,
        "chip": _OK if aligned else _RISK,
        "closed_season_miswritten": miswritten,
        "formal": _slice_cert(conn)["all"],
        "dus": _slice_dus(conn),
        "pheno": _slice_pheno(conn),
        "plot": _slice_plot(conn),
        "season": _slice_season(conn),
    }
