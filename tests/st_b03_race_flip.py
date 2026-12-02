"""埋雷复现·并发段：两路抢「关季性状互斥」缺持锁仍双成（须红）。

占位键：season_trait:{season_id}（关季性状互斥）。
落败会话仅留关季争用痕（审计「争用失败」），正式误放栏禁再落。
P6 压迫轮次 > 110：RACE_ROUNDS = 120。

本文件只验证并发互斥，不写修册（甲/乙）取舍正文。
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

RACE_ROUNDS = 120  # P6 压迫目标 > 110


def _open_season_with_plot(client, auth, code: str):
    r = client.post(
        "/api/trials/seasons",
        headers=auth,
        json={"code": code, "crop": "水稻", "region": "东北", "year": 2030},
    )
    assert r.status_code == 200, r.text
    season_id = r.json()["id"]
    vars_ = client.get("/api/trials/varieties", headers=auth).json()["items"]
    variety = next(v for v in vars_ if v["crop"] == "水稻" and "CK" not in v["code"])
    e = client.post(
        "/api/trials/entries",
        headers=auth,
        json={"season_id": season_id, "variety_id": variety["id"]},
    )
    p = client.post(
        "/api/plots",
        headers=auth,
        json={
            "season_id": season_id,
            "entry_id": e.json()["id"],
            "plot_code": f"P-RACE-{season_id}",
            "replicate_no": 1,
            "plot_role": "candidate",
            "area_m2": 20.0,
        },
    )
    assert p.status_code == 200, p.text
    return season_id, p.json()["id"]


def _pheno_count(client, auth, season_id: int) -> int:
    return len(
        client.get(f"/api/phenotypes?season_id={season_id}", headers=auth).json()["items"]
    )


def test_close_vs_write_mutex_rounds(client, auth):
    """120 轮并发：关季落定后正式性状栏必须锁死，争用只留痕不落库。"""
    contended_rounds = 0
    traceless_contention = 0
    leftover_locks = 0
    for i in range(RACE_ROUNDS):
        season_id, plot_id = _open_season_with_plot(client, auth, f"SQ-B03-RACE-{i:03d}")
        barrier = threading.Barrier(2)
        outcomes: dict[str, int] = {}

        def close_call():
            barrier.wait()
            r = client.post(f"/api/trials/seasons/{season_id}/close", headers=auth)
            outcomes["close"] = r.status_code

        def write_call():
            barrier.wait()
            r = client.post(
                "/api/phenotypes",
                headers=auth,
                json={"plot_id": plot_id, "trait_code": "T-PH", "value_num": 100.0 + i},
            )
            outcomes["write"] = r.status_code

        t1 = threading.Thread(target=close_call)
        t2 = threading.Thread(target=write_call)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        assert outcomes["close"] == 200, f"第 {i} 轮关季失败: {outcomes}"
        if outcomes["write"] == 409:
            contended_rounds += 1
            key = f"season_trait:{season_id}"
            logs = client.get("/api/audit/logs?limit=300", headers=auth).json()["items"]
            if not any(a["target"] == key and a["action"] == "争用失败" for a in logs):
                traceless_contention += 1

        # 关季已落定（200），无论并发写口结果如何，正式性状栏此后必须禁写
        again = client.post(
            "/api/phenotypes",
            headers=auth,
            json={"plot_id": plot_id, "trait_code": "T-HD", "value_num": 88.0},
        )
        assert again.status_code == 409, (
            f"第 {i} 轮：关季落定后写口仍 {again.status_code}，正式误放栏未锁死"
        )

        locks = client.get("/api/locks", headers=auth).json()["items"]
        if any(l["lock_key"] == f"season_trait:{season_id}" for l in locks):
            leftover_locks += 1

        # 账实同验：关季后性状行数必须冻结
        frozen = _pheno_count(client, auth, season_id)
        after = client.post(
            "/api/phenotypes",
            headers=auth,
            json={"plot_id": plot_id, "trait_code": "T-GL", "value_num": 2.0},
        )
        assert after.status_code == 409
        assert _pheno_count(client, auth, season_id) == frozen

    assert contended_rounds > 0, "120 轮并发未观察到任何争用，压迫未生效"
    assert traceless_contention == 0, "落败会话存在未留「争用失败」痕的轮次"
    assert leftover_locks == 0, "互斥占位键事务结束后不得残留行锁"


def test_held_mutex_blocks_both_gates_without_double_write(client, auth):
    """确定性互斥：占位键被持时，关季闸与性状写口都不得双成，且正式栏零增。"""
    season_id, plot_id = _open_season_with_plot(client, auth, "SQ-B03-RACE-HOLD")
    key = f"season_trait:{season_id}"
    held = client.post(
        "/api/locks/acquire", headers=auth, json={"lock_key": key, "ttl_seconds": 120}
    )
    assert held.status_code == 200, held.text
    before = _pheno_count(client, auth, season_id)

    blocked_write = client.post(
        "/api/phenotypes",
        headers=auth,
        json={"plot_id": plot_id, "trait_code": "T-GL", "value_num": 2.5},
    )
    assert blocked_write.status_code == 409, (
        f"互斥键被持时性状写口须争用失败，实得 {blocked_write.status_code}"
    )
    assert _pheno_count(client, auth, season_id) == before, "落败写口不得在正式误放栏落库"

    blocked_close = client.post(f"/api/trials/seasons/{season_id}/close", headers=auth)
    assert blocked_close.status_code == 409, (
        f"互斥键被持时关季闸须争用失败，实得 {blocked_close.status_code}"
    )

    logs = client.get("/api/audit/logs?limit=300", headers=auth).json()["items"]
    traces = [a for a in logs if a["target"] == key and a["action"] == "争用失败"]
    assert traces, "落败会话须留「争用失败」审计痕"

    # 释放后两路恢复正常：先写成功，再关季，关季后写口再被真态拒
    assert client.post("/api/locks/release", headers=auth, json={"lock_key": key}).status_code == 200
    ok_write = client.post(
        "/api/phenotypes",
        headers=auth,
        json={"plot_id": plot_id, "trait_code": "T-GL", "value_num": 2.5},
    )
    assert ok_write.status_code == 200, ok_write.text
    assert _pheno_count(client, auth, season_id) == before + 1
    assert client.post(f"/api/trials/seasons/{season_id}/close", headers=auth).status_code == 200
    final = client.post(
        "/api/phenotypes",
        headers=auth,
        json={"plot_id": plot_id, "trait_code": "T-RS", "value_num": 3.0},
    )
    assert final.status_code == 409
    assert _pheno_count(client, auth, season_id) == before + 1


def test_mutex_key_shared_by_both_services():
    """结构性钉死：关季服务与性状写口共用同一互斥键，禁止一处注释救齐三红。"""
    pheno_src = (BACKEND / "phenotype_svc.py").read_text(encoding="utf-8")
    trial_src = (BACKEND / "trial_svc.py").read_text(encoding="utf-8")
    db_src = (BACKEND / "db.py").read_text(encoding="utf-8")
    assert "season_trait:" in pheno_src, "性状写口未声明「关季性状互斥」占位键"
    assert "season_trait:" in trial_src, "关季闸未与写口共用同一互斥键"
    assert "SEASON_TRAIT_LOCK_PREFIX" in db_src, "互斥键定义须收口在 db 层，禁止各写一套"
