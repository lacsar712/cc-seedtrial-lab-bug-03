#!/usr/bin/env python3
"""并发双请求脚本：race_st_b03_flip

对「关季闸 ↔ 性状写口」两路做 120 轮（P6 压迫目标 > 110）真实线程并发，
逐轮核验：
  1. 关季必成（200），关季落定后性状写口必 409，正式记载行数冻结；
  2. 落败会话只留「争用失败」痕，phenotype_records 不增；
  3. 互斥占位键 season_trait:{id} 事务收尾后零残留。

用法：
  python3 race_st_b03_flip.py            # 独立临时库，120 轮
  ROUNDS=130 python3 race_st_b03_flip.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

ROUNDS = int(os.environ.get("ROUNDS", "120"))
assert ROUNDS > 110, "P6 压迫目标须大于 110"


def _bootstrap():
    tmp_dir = tempfile.mkdtemp(prefix="race_st_b03_")
    db_path = Path(tmp_dir) / "race.db"
    os.environ["SEEDTRIAL_DB"] = str(db_path)
    import db as dbmod
    import app as appmod
    from fastapi.testclient import TestClient

    dbmod.DB_PATH = db_path
    dbmod.init_db(force=True)
    client = TestClient(appmod.app)
    with client:  # 触发 startup
        token = client.post(
            "/api/auth/login", json={"username": "dispatcher", "password": "seedtrial"}
        ).json()["token"]
    return client, {"Authorization": f"Bearer {token}"}


def _season_with_plot(client, auth, code: str):
    sid = client.post(
        "/api/trials/seasons",
        headers=auth,
        json={"code": code, "crop": "水稻", "region": "东北", "year": 2031},
    ).json()["id"]
    variety = next(
        v
        for v in client.get("/api/trials/varieties", headers=auth).json()["items"]
        if v["crop"] == "水稻" and "CK" not in v["code"]
    )
    eid = client.post(
        "/api/trials/entries",
        headers=auth,
        json={"season_id": sid, "variety_id": variety["id"]},
    ).json()["id"]
    pid = client.post(
        "/api/plots",
        headers=auth,
        json={
            "season_id": sid,
            "entry_id": eid,
            "plot_code": f"P-SCRIPT-{sid}",
            "replicate_no": 1,
            "plot_role": "candidate",
            "area_m2": 20.0,
        },
    ).json()["id"]
    return sid, pid


def _pheno_n(client, auth, sid: int) -> int:
    return len(client.get(f"/api/phenotypes?season_id={sid}", headers=auth).json()["items"])


def main() -> int:
    client, auth = _bootstrap()
    # 口径说明：并发两路在 SQLite 写锁下被线性化。写请求若先于关季提交，
    # 写时季节真态为 open，双双 200 是合法结果，不算互斥突破；真正的双成
    # 违规只可能表现为「关季落定后写口仍成功/行数增长」（post_close_leak）。
    stats = {"write_before_close_200": 0, "write_lost_409": 0, "post_close_leak": 0,
             "traceless": 0, "lock_left": 0, "close_failed": 0}
    for i in range(ROUNDS):
        sid, pid = _season_with_plot(client, auth, f"SQ-SCRIPT-{i:03d}")
        barrier = threading.Barrier(2)
        outcome: dict[str, int] = {}

        def gate_close():
            barrier.wait()
            outcome["close"] = client.post(f"/api/trials/seasons/{sid}/close", headers=auth).status_code

        def gate_write():
            barrier.wait()
            outcome["write"] = client.post(
                "/api/phenotypes",
                headers=auth,
                json={"plot_id": pid, "trait_code": "T-PH", "value_num": 101.0 + i},
            ).status_code

        t1, t2 = threading.Thread(target=gate_close), threading.Thread(target=gate_write)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        if outcome.get("close") != 200:
            stats["close_failed"] += 1
        if outcome.get("write") == 200:
            stats["write_before_close_200"] += 1  # 写先线性化，合法
        if outcome.get("write") == 409:
            stats["write_lost_409"] += 1  # 落败会话
            key = f"season_trait:{sid}"
            logs = client.get("/api/audit/logs?limit=300", headers=auth).json()["items"]
            if not any(a["target"] == key and a["action"] == "争用失败" for a in logs):
                stats["traceless"] += 1

        # 红线：关季既已落定，正式性状栏必须冻结（再写必 409 且零增）
        frozen = _pheno_n(client, auth, sid)
        leak = client.post(
            "/api/phenotypes",
            headers=auth,
            json={"plot_id": pid, "trait_code": "T-HD", "value_num": 90.0},
        )
        if leak.status_code != 409 or _pheno_n(client, auth, sid) != frozen:
            stats["post_close_leak"] += 1

        locks = client.get("/api/locks", headers=auth).json()["items"]
        if any(l["lock_key"] == f"season_trait:{sid}" for l in locks):
            stats["lock_left"] += 1

    print(f"[race_st_b03_flip] rounds={ROUNDS}")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    violations = ["post_close_leak", "traceless", "lock_left", "close_failed"]
    bad = [k for k in violations if stats[k] != 0]
    if bad:
        print(f"FAIL 互斥被突破: {bad}")
        return 1
    if stats["write_lost_409"] == 0:
        print("FAIL 120 轮压迫未观察到落败会话，未形成真争用")
        return 1
    print("PASS 关季性状互斥成立：关季落定后正式性状零增，落败方均留争用痕，无残锁")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
