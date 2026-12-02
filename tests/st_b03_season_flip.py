"""埋雷复现·甲路径：关季态反转后门仍落 formal 性状。

夹具「关季态被映成开放」：关闭试验季后，性状写口（单条/批量）必须在
同一事务内核验关季真态并整体失败，phenotype_records 正式记载零增。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def _closed_season_with_plot(client, auth, code: str = "SQ-B03-甲"):
    """造一个已关季且带小区的试验季，返回 (season_id, plot_id)。"""
    r = client.post(
        "/api/trials/seasons",
        headers=auth,
        json={"code": code, "crop": "水稻", "region": "长江中游", "year": 2027},
    )
    assert r.status_code == 200, r.text
    season_id = r.json()["id"]
    vars_ = client.get("/api/trials/varieties", headers=auth).json()["items"]
    variety = next(v for v in vars_ if v["crop"] == "水稻" and "CK" not in v["code"])
    e = client.post(
        "/api/trials/entries",
        headers=auth,
        json={"season_id": season_id, "variety_id": variety["id"], "entry_role": "candidate"},
    )
    assert e.status_code == 200, e.text
    entry_id = e.json()["id"]
    p = client.post(
        "/api/plots",
        headers=auth,
        json={
            "season_id": season_id,
            "entry_id": entry_id,
            "plot_code": f"P-B03A-{season_id}",
            "replicate_no": 1,
            "plot_role": "candidate",
            "area_m2": 20.0,
        },
    )
    assert p.status_code == 200, p.text
    plot_id = p.json()["id"]
    c = client.post(f"/api/trials/seasons/{season_id}/close", headers=auth)
    assert c.status_code == 200, c.text
    return season_id, plot_id


def _pheno_count(client, auth, season_id: int) -> int:
    rows = client.get(
        f"/api/phenotypes?season_id={season_id}", headers=auth
    ).json()["items"]
    return len(rows)


def test_closed_season_rejects_single_phenotype_write(client, auth):
    """关季后单条性状记载必须 409，正式记载不增。"""
    season_id, plot_id = _closed_season_with_plot(client, auth)
    before = _pheno_count(client, auth, season_id)

    r = client.post(
        "/api/phenotypes",
        headers=auth,
        json={"plot_id": plot_id, "trait_code": "T-PH", "value_num": 118.5},
    )
    assert r.status_code == 409, f"关季写口应被同事务核验拒绝，实得 {r.status_code}: {r.text}"

    after = _pheno_count(client, auth, season_id)
    assert after == before, "关季事务必须失败，phenotype_records 正式记载零增"


def test_closed_season_rejects_batch_phenotype_write(client, auth):
    """关季后批量性状写口同样是后门，必须整笔拒写、零增。"""
    season_id, plot_id = _closed_season_with_plot(client, auth, code="SQ-B03-甲批")
    before = _pheno_count(client, auth, season_id)

    r = client.post(
        "/api/phenotypes/batch",
        headers=auth,
        json={
            "plot_id": plot_id,
            "readings": [
                {"trait_code": "T-PH", "value_num": 119.0},
                {"trait_code": "T-HD", "value_num": 95.0},
            ],
        },
    )
    assert r.status_code == 409, f"关季批量写口应被拒绝，实得 {r.status_code}: {r.text}"
    assert _pheno_count(client, auth, season_id) == before


def test_closed_season_blocked_write_leaves_audit_trace(client, auth):
    """落败写口只能留关季争用/拒绝痕，正式误放栏不得落库。"""
    season_id, plot_id = _closed_season_with_plot(client, auth, code="SQ-B03-甲痕")
    r = client.post(
        "/api/phenotypes",
        headers=auth,
        json={"plot_id": plot_id, "trait_code": "T-RS", "value_num": 4.0},
    )
    assert r.status_code == 409
    logs = client.get("/api/audit/logs?limit=300", headers=auth).json()["items"]
    recent = [a for a in logs if a["target"].startswith("season_trait:") or a["action"] == "关季拒记性状"]
    assert recent, "落败会话须留关季争用痕（审计），不得静默放行"


def test_open_season_phenotype_write_still_allowed(client, auth):
    """修关季闸不得误伤开放季：开放态写口仍应成功。"""
    r = client.post(
        "/api/trials/seasons",
        headers=auth,
        json={"code": "SQ-B03-甲开", "crop": "玉米", "region": "东北", "year": 2028},
    )
    season_id = r.json()["id"]
    vars_ = client.get("/api/trials/varieties", headers=auth).json()["items"]
    variety = next(v for v in vars_ if v["crop"] == "玉米" and "CK" not in v["code"])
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
            "plot_code": "P-B03OPEN-1",
            "replicate_no": 1,
            "plot_role": "candidate",
            "area_m2": 25.0,
        },
    )
    ok = client.post(
        "/api/phenotypes",
        headers=auth,
        json={"plot_id": p.json()["id"], "trait_code": "T-PH", "value_num": 130.0},
    )
    assert ok.status_code == 200, ok.text
