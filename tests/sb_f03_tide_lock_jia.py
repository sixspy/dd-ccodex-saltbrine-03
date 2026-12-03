"""
SB-F03 · 甲写法回归测试（工单号 saltbrine-03 / 缺陷号 TDC-03）

本单裁定采用【甲口径】作为唯一正确性口径（见
records/decision_jia_caliber_saltbrine-03.md）：

  蒸发正式落笔（手工 / 折光 live）必须在【同一个数据库事务】内核验：
    1) 纳潮池账木牌锁钉的锁定态（与西滩闸铁链锈蚀编号同源）；
    2) 操作者写身份（writer，库内复核，只读席不得代签）。
  西滩 XT-03 交接时闸链松半扣、锁钉未入座（lock_state='open'），
  此时一切正式蒸发写入必须失败，sb_evap_reading 正式点零增。

乙口径（未锁仅影子草案、锁后原子升正）本单不实现，以免正确性口径混用；
其页面观察面由 tests/sb_f03_evap_lamp_yi.py 守护（写口灯必须随同源锁态
红/绿，未锁不得亮绿灯）。

纪律：本文件在实现前运行必须见红（TDC-03 复现：未锁仍采集）。
"""
from __future__ import annotations

import pytest

from backend.evaporate_flow import EvaporateReadingFlow
from backend.identity import OperatorProfile
from backend.policy import PolicyViolation

GATE_KEY = "XT-03"
POND = "XT-03"
SEAL_NO = "XT-GATE-03"
WRITER_PWD = "brine-demo"


def _login(c, username: str = "salter", password: str = WRITER_PWD) -> str:
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"X-Saltbrine-Token": token}


def _formal_count(store) -> int:
    return store.fetch_one("SELECT COUNT(*) AS c FROM sb_evap_reading")["c"]


def _seeded_xt03_ledger_id(store) -> int:
    row = store.fetch_one(
        "SELECT id FROM sb_tide_ledger WHERE pond_code=? ORDER BY id ASC LIMIT 1",
        (POND,),
    )
    assert row is not None, "种子应包含西滩 XT-03 池账"
    return int(row["id"])


def _manual_body(lid: int, brix: float = 21.3, pool: str = "XT-03-EV1") -> dict:
    return {
        "pool_code": pool,
        "brix_value": brix,
        "surface_temp_c": 27.5,
        "humidity_pct": None,
        "tide_ledger_id": lid,
    }


# ---------------------------------------------------------------------------
# 0) TDC-03 原始复现：未锁仍采集 —— 红的核心证据
# ---------------------------------------------------------------------------

def test_tdc03_reproduce_unlocked_gate_still_collects_is_blocked(client):
    """先按现状走一遍：用 API 登记西滩池账（不做任何锁钉），随后正式采集。

    修复前系统无锁态闸，返回 200 且正式点 +1 —— 本断言必须在见红阶段失败，
    以证明 TDC-03「未锁仍采集」被真实复现。
    """
    c, store = client
    token = _login(c)

    tide = c.post(
        "/api/tide/ledgers",
        headers=_h(token),
        json={
            "pond_code": POND,
            "tide_date": "2026-12-03",
            "inflow_cubic": 640.0,
            "salinity_start": 2.4,
            "salinity_end": 3.6,
            "note": "西滩夜班交接·闸链松半扣（TDC-03 复现）",
        },
    )
    assert tide.status_code == 200, tide.text
    lid = tide.json()["item"]["id"]

    before = _formal_count(store)
    resp = c.post(
        "/api/evap/readings/manual",
        headers=_h(token),
        json=_manual_body(lid),
    )

    assert resp.status_code in (403, 409), (
        f"TDC-03 未锁仍采集未被拦截：HTTP {resp.status_code} {resp.text}"
    )
    detail = resp.json().get("detail") or {}
    code = detail.get("code") if isinstance(detail, dict) else None
    assert code in {"TIDE_LOCK_OPEN", "GATE_CONTENTION", "WRITER_IDENTITY"}, resp.text
    assert _formal_count(store) == before, "未锁状态下不得新增蒸发正式点"


# ---------------------------------------------------------------------------
# 1) 甲口径：未锁 → 正式写失败且零增（手工 + live 两条写口）
# ---------------------------------------------------------------------------

def test_jia_unlocked_manual_write_fails_with_zero_formal_points(client):
    c, store = client
    token = _login(c)
    lid = _seeded_xt03_ledger_id(store)
    gate = store.fetch_one("SELECT lock_state FROM sb_gate_plaque WHERE gate_key=?", (GATE_KEY,))
    assert gate is not None and gate["lock_state"] == "open", "交接现场应为未锁定"

    before = _formal_count(store)
    resp = c.post("/api/evap/readings/manual", headers=_h(token), json=_manual_body(lid))
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "TIDE_LOCK_OPEN", resp.text
    assert _formal_count(store) == before


def test_jia_unlocked_live_write_fails_with_zero_formal_points(client):
    c, store = client
    token = _login(c)
    lid = _seeded_xt03_ledger_id(store)
    assert c.post("/api/stubs/refract/connect", headers=_h(token),
                  json={"cable_id": "RFX-XT-03"}).status_code == 200

    before = _formal_count(store)
    resp = c.post(
        "/api/evap/readings/live",
        headers=_h(token),
        json={"pool_code": "XT-03-EV2", "surface_temp_c": 28.0, "tide_ledger_id": lid},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "TIDE_LOCK_OPEN", resp.text
    assert _formal_count(store) == before


def test_jia_service_layer_checks_lock_and_identity_in_one_transaction(client):
    """直接调服务：未锁时抛 PolicyViolation，且事务回滚无插入。"""
    c, store = client
    _login(c)  # 确保会话/身份服务可用
    op = store.fetch_one("SELECT * FROM sb_operator WHERE username='salter'")
    actor = OperatorProfile(
        id=op["id"], username=op["username"], role=op["role"], display_name=op["display_name"]
    )
    lid = _seeded_xt03_ledger_id(store)
    flow = EvaporateReadingFlow(store)
    before = _formal_count(store)

    with pytest.raises(PolicyViolation) as exc:
        flow.sample_manual(actor, "XT-03-EV9", 22.0, 28.0, None, lid)
    assert exc.value.code == "TIDE_LOCK_OPEN"
    assert _formal_count(store) == before


# ---------------------------------------------------------------------------
# 2) 身份鉴权：只读席不得代签蒸发写口（HTTP 层 403 + 事务内复核双保险）
# ---------------------------------------------------------------------------

def test_jia_viewer_readonly_cannot_sign_evap_write(client):
    c, store = client
    writer = _login(c, "salter")
    viewer = _login(c, "viewer")
    lid = _seeded_xt03_ledger_id(store)

    # 只读席即便面对已锁/未锁闸，也必须先被身份闸拦下
    before = _formal_count(store)
    resp = c.post(
        "/api/evap/readings/manual",
        headers=_h(viewer),
        json=_manual_body(lid),
    )
    assert resp.status_code == 403, resp.text
    assert _formal_count(store) == before

    # 未登录
    anon = c.post("/api/evap/readings/manual", json=_manual_body(lid))
    assert anon.status_code in (401, 403)


# ---------------------------------------------------------------------------
# 3) 同源锁钉 lifecycle：核验编号 + 抄录温差风向 + 足印后锁定，正式点才增
# ---------------------------------------------------------------------------

def test_jia_lock_with_same_source_nail_then_formal_write_succeeds(client):
    c, store = client
    token = _login(c)
    lid = _seeded_xt03_ledger_id(store)

    lock = c.post(
        f"/api/tide/gates/{GATE_KEY}/lock",
        headers=_h(token),
        json={
            "nail_no": SEAL_NO,
            "chain_no": SEAL_NO,
            "temp_nail_c": 3.2,
            "temp_plaque_c": 11.8,
            "wind_dir": "西北风",
            "wind_level": "3级",
            "footprint_code": "FOOT-XT-03-01",
            "note": "夜班交接：锁钉入座，温差/风向已抄录",
        },
    )
    assert lock.status_code == 200, lock.text
    item = lock.json()["item"]
    assert item["lock_state"] == "locked"
    assert item["source_seal_no"] == SEAL_NO
    assert abs(item["temp_diff_c"] - (3.2 - 11.8)) < 1e-6
    assert item["wind_dir"] == "西北风"

    before = _formal_count(store)
    ok = c.post("/api/evap/readings/manual", headers=_h(token), json=_manual_body(lid, brix=22.7))
    assert ok.status_code == 200, ok.text
    assert _formal_count(store) == before + 1
    row = ok.json()["item"]
    assert row["brix_value"] == 22.7
    assert row["pool_code"] == "XT-03-EV1"

    # 锁态与写口灯状态同源
    status = c.get("/api/tide/lock-status", headers=_h(token)).json()
    xt = next(g for g in status["gates"] if g["gate_key"] == GATE_KEY)
    assert xt["lock_state"] == "locked"
    assert xt["write_port_open"] is True
    assert xt["lamp"] == "green"


def test_jia_lock_rejects_verbal_or_mismatched_seal_number(client):
    """禁止口述锁态代签：锁钉/链号与木牌同源编号不符 → 拒绝且保持 open。"""
    c, store = client
    token = _login(c)

    bad = c.post(
        f"/api/tide/gates/{GATE_KEY}/lock",
        headers=_h(token),
        json={
            "nail_no": "口头说锁了-999",
            "chain_no": SEAL_NO,
            "temp_nail_c": 3.2,
            "temp_plaque_c": 11.8,
            "wind_dir": "西北风",
        },
    )
    assert bad.status_code == 409, bad.text
    assert bad.json()["detail"]["code"] == "SEAL_SOURCE_MISMATCH"
    gate = store.fetch_one("SELECT lock_state FROM sb_gate_plaque WHERE gate_key=?", (GATE_KEY,))
    assert gate["lock_state"] == "open"

    # 缺少温差/风向抄录也不得锁钉
    missing = c.post(
        f"/api/tide/gates/{GATE_KEY}/lock",
        headers=_h(token),
        json={"nail_no": SEAL_NO, "chain_no": SEAL_NO},
    )
    assert missing.status_code in (422, 409)


def test_jia_gate_double_manual_verify_records_two_rounds(client):
    """西滩铁链锈蚀编号与池账木牌须手工核对两遍：两轮一致才留痕。"""
    c, _store = client
    token = _login(c)
    for round_no in (1, 2):
        r = c.post(
            f"/api/tide/gates/{GATE_KEY}/verify",
            headers=_h(token),
            json={
                "round": round_no,
                "chain_rust_no_seen": SEAL_NO,
                "plaque_nail_no_seen": SEAL_NO,
                "note": f"第{round_no}遍手工核对",
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()["item"]["matched"] == 1 or r.json()["item"]["matched"] is True
    recs = c.get(f"/api/tide/gates/{GATE_KEY}/verify", headers=_h(token)).json()["items"]
    assert len(recs) == 2
    assert {r["round"] for r in recs} == {1, 2}

    mismatch = c.post(
        f"/api/tide/gates/{GATE_KEY}/verify",
        headers=_h(token),
        json={
            "round": 1,
            "chain_rust_no_seen": "XT-GATE-03",
            "plaque_nail_no_seen": "XT-WRONG-03",
        },
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "GATE_NUMBER_MISMATCH"
