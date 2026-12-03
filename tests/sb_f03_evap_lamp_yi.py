"""
SB-F03 · 乙观察面测试（工单号 saltbrine-03）：蒸发采集页「未锁写口绿灯」。

工单对乙写法的观察点定义为：失败测乙盯【蒸发采集页未锁写口绿灯】——
西滩 XT-03 池账木牌锁钉未锁定（闸链松半扣）时，蒸发采集页的正式写口
指示灯绝不能仍亮绿色、写口不得处于开启态。

本单实现口径择甲（同一事务硬核验，见 sb_f03_tide_lock_jia.py 与
records/decision_jia_caliber_saltbrine-03.md），因此灯态是甲口径锁态的
只读投影：灯与池账木牌锁钉【同源】，由 /api/tide/lock-status 单一数据源
驱动；不实现乙口径的影子草案/原子升正，不做两套正确性口径混用。

纪律：本文件在实现前运行必须见红（页面无灯、状态接口 404、错误绿灯）。
"""
from __future__ import annotations

GATE_KEY = "XT-03"
SEAL_NO = "XT-GATE-03"


def _login(c, username: str = "salter", password: str = "brine-demo") -> str:
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"X-Saltbrine-Token": token}


# ---------------------------------------------------------------------------
# 页面静态契约：五个验收页中与本缺陷相关的三页必须有同源锁态灯/对读面板
# ---------------------------------------------------------------------------

def test_evaporate_page_renders_write_port_lamp_mount(client):
    c, _store = client
    html = c.get("/evaporate").text
    assert 'data-sb-page="evaporate"' in html
    # 写口灯挂载点 + 明确的「写口/锁钉」语义
    assert 'id="sb-evap-write-lamp"' in html, "蒸发采集页缺少写口指示灯挂载点"
    assert "锁钉" in html and "西滩" in html, "蒸发采集页须对照西滩池账木牌锁钉"
    # 手工采集表单的提交钮必须可被灯态受控（data-port-state）
    assert 'id="sb-evap-submit"' in html


def test_evaporate_assets_drive_lamp_from_same_source_status(client):
    c, _store = client
    js = c.get("/assets/app.js").text
    assert "/api/tide/lock-status" in js, "前端灯态必须取自同源锁态接口"
    assert "sb-lamp" in js and "sb-lamp-red" in js and "sb-lamp-green" in js
    assert "write_port_open" in js
    css = c.get("/assets/app.css").text
    assert ".sb-lamp-green" in css and ".sb-lamp-red" in css


def test_ponds_page_has_gate_plaque_lock_panel(client):
    c, _store = client
    html = c.get("/ponds").text
    assert 'id="sb-gate-panel"' in html, "纳潮池页缺少池账木牌/闸链锁钉面板"
    assert "木牌" in html and "锁钉" in html and "西滩闸" in html
    assert 'id="sb-gate-lock-form"' in html or "sb-gate-lock-form" in html


def test_index_page_has_west_beach_gate_lamp(client):
    c, _store = client
    html = c.get("/index").text
    assert 'id="sb-index-gate-lamp"' in html, "盐田首页缺少西滩闸锁态灯"


def test_stubs_page_has_inspection_crossread_panel(client):
    c, _store = client
    html = c.get("/stubs").text
    assert 'id="sb-inspect-crossread"' in html, "空桩巡检页缺少巡检抽测对读面板"


def test_seal_page_remains_formal_ledger(client):
    """卤度封存页验收：正式封存册仍可读，种子 SEAL-DEMO01 不被 f03 改动影响。"""
    c, _store = client
    token = _login(c, "viewer")
    r = c.get("/api/seal/list", headers=_h(token))
    assert r.status_code == 200, r.text
    codes = [item["seal_code"] for item in r.json()["items"]]
    assert "SEAL-DEMO01" in codes


# ---------------------------------------------------------------------------
# 灯态数据契约：未锁 → 红/关闭；锁定 → 绿/开启（与甲口径同一数据源）
# ---------------------------------------------------------------------------

def test_lock_status_api_shows_west_beach_red_when_open(client):
    c, _store = client
    token = _login(c, "viewer")  # 只读席可读灯态
    r = c.get("/api/tide/lock-status", headers=_h(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert "gates" in body and "west_beach" in body
    xt = next((g for g in body["gates"] if g["gate_key"] == GATE_KEY), None)
    assert xt is not None, "锁态接口必须包含西滩 XT-03"
    assert xt["lock_state"] == "open"
    assert xt["lamp"] == "red"
    assert xt["write_port_open"] is False
    assert xt["source_seal_no"] == SEAL_NO
    assert xt["chain_rust_no"] == SEAL_NO and xt["plaque_nail_no"] == SEAL_NO
    assert float(xt["chain_loose_half_turns"]) == 0.5
    # 首页/蒸发页共用的头条灯态
    assert body["west_beach"]["lamp"] == "red"
    assert body["evap_write_port"]["open"] is False


def test_lamp_turns_green_only_after_same_source_lock(client):
    c, _store = client
    token = _login(c)
    before = c.get("/api/tide/lock-status", headers=_h(token)).json()
    xt0 = next(g for g in before["gates"] if g["gate_key"] == GATE_KEY)
    assert xt0["lamp"] == "red"

    lock = c.post(
        f"/api/tide/gates/{GATE_KEY}/lock",
        headers=_h(token),
        json={
            "nail_no": SEAL_NO,
            "chain_no": SEAL_NO,
            "temp_nail_c": 3.0,
            "temp_plaque_c": 11.5,
            "wind_dir": "西北风",
            "wind_level": "3级",
            "footprint_code": "FOOT-YI-02",
        },
    )
    assert lock.status_code == 200, lock.text

    after = c.get("/api/tide/lock-status", headers=_h(token)).json()
    xt1 = next(g for g in after["gates"] if g["gate_key"] == GATE_KEY)
    assert xt1["lock_state"] == "locked"
    assert xt1["lamp"] == "green"
    assert xt1["write_port_open"] is True
    assert after["evap_write_port"]["open"] is True


def test_lamp_endpoint_requires_auth(client):
    c, _store = client
    r = c.get("/api/tide/lock-status")
    assert r.status_code in (401, 403)
