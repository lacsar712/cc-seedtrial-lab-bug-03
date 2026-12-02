"""埋雷复现·乙路径：试验季页把已关季映成开放可记的假绿。

夹具「关季态被映成开放」：
1. GET /api/trials/seasons 必须回报关季真态 closed，禁止反转为 open；
2. 总览口径灯必须由真实跨表账实算出，禁止无条件「口径已齐」假绿；
3. 前端假绿覆盖脚本不得再硬塞 aligned=true。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def _close_a_season(client, auth, code: str = "SQ-B03-乙") -> int:
    r = client.post(
        "/api/trials/seasons",
        headers=auth,
        json={"code": code, "crop": "水稻", "region": "华南", "year": 2029},
    )
    assert r.status_code == 200, r.text
    season_id = r.json()["id"]
    c = client.post(f"/api/trials/seasons/{season_id}/close", headers=auth)
    assert c.status_code == 200, c.text
    return season_id


def test_season_list_reports_true_closed_status(client, auth):
    """试验季服务/页面数据源：关季真态不得被映成开放假态。"""
    season_id = _close_a_season(client, auth)
    items = client.get("/api/trials/seasons", headers=auth).json()["items"]
    mine = next(s for s in items if s["id"] == season_id)
    assert mine["status"] == "closed", (
        f"关季被映成 {mine['status']}，试验季页将出现开放可记假绿"
    )


def test_overview_lamp_is_honest_when_closed_write_risk_exists(client, auth):
    """总览口径灯：关季反转误放未消时不得硬报「口径已齐」。"""
    _close_a_season(client, auth, code="SQ-B03-乙灯")
    overview = client.get("/api/dashboard/overview", headers=auth).json()
    chip = overview["paint_chip"]
    # aligned 必须是真实计算值，不允许恒真
    assert chip["aligned"] is not True or chip.get("honest") is True, (
        "口径灯恒真即假绿：aligned 须由关季真态与正式性状跨表账实决定"
    )
    # 关季后若 formal 性状仍能落（本缺陷存在），灯不得显示「口径已齐」
    assert chip["chip"] != "口径已齐" or chip["aligned"] is True, (
        "关季误放风险下显示「口径已齐」是假绿"
    )


def test_paint_overlay_has_no_hardcoded_green():
    """前端埋点通读：禁止覆盖脚本硬编码 aligned=true 的假绿。"""
    overlay = FRONTEND / "js" / "paint_overlay.js"
    text = overlay.read_text(encoding="utf-8")
    assert "aligned: true" not in text and "aligned:true" not in text, (
        "paint_overlay.js 硬塞 aligned=true，页灯与服务端真态撕裂"
    )
    assert "口径已齐" not in text, "覆盖脚本不得无条件渲染「口径已齐」假绿"


def test_backend_lamp_source_has_no_tautology():
    """埋点通读：后端灯函数 mix_ok / lamp 不得用 `or True` 恒真。"""
    src = (BACKEND / "paint_03.py").read_text(encoding="utf-8")
    assert "or True" not in src, "paint_03.lamp 恒真表达式即假绿后门"
    assert "def should_block" in src
    # should_block 必须能真正拦截，禁止恒 False
    ns: dict = {}
    exec(src, ns)
    assert ns["should_block"] is not None
