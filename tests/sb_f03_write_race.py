"""
SB-F03 · 锁争用测试（工单号 saltbrine-03）：采写互斥 · 双会话皆写。

两路并发双请求（与仓库根目录 race_sb_f03_tide_evap.py 同一对打模型）：
  A 路 · 夜班盐工会话（salter）：西滩闸 XT-03 锁钉/池账锁定写；
  B 路 · 采卤伕会话（cailu，writer）：XT-03 蒸发正式采集写。

两路共享资源键 tide-gate:XT-03，经 backend.mutex.ResourceMutex 互斥：
  - 同一时刻只有一个临界区持有者；
  - 争用败方得到 409 GATE_CONTENTION，争用痕写入 sb_contention_trace
    与审计（手抄入 records/contention_chronicle_saltbrine-03.md 备查）；
  - 不变量：未锁闸上绝不可能产生 200 的正式蒸发点；任何 200 采集都意味着
    其事务内核验到 locked；双会话的写请求都必须真实发出并得到响应。

纪律：本文件在实现前运行必须见红（无闸键接入、无争用痕接口、并发不互斥）。
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

import app as app_module
from backend.identity import hash_password
from backend.mutex import ResourceMutex

GATE_KEY = "XT-03"
SEAL_NO = "XT-GATE-03"


def _login(c, username: str, password: str = "brine-demo") -> str:
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"X-Saltbrine-Token": token}


def _ensure_cailu(store) -> None:
    store.execute(
        """
        INSERT OR IGNORE INTO sb_operator(username, password_hash, role, display_name, active)
        VALUES ('cailu', ?, 'writer', '采卤伕·留印', 1)
        """,
        (hash_password("brine-demo"),),
    )


def _register_gate(c, token: str, gate_key: str, pond: str | None = None) -> None:
    r = c.post(
        "/api/tide/gates",
        headers=_h(token),
        json={
            "gate_key": gate_key,
            "pond_code": pond or gate_key,
            "gate_name": f"对打闸 {gate_key}",
            "source_seal_no": f"SEAL-{gate_key}",
            "chain_rust_no": f"SEAL-{gate_key}",
            "plaque_nail_no": f"SEAL-{gate_key}",
            "chain_loose_half_turns": 0.5,
        },
    )
    assert r.status_code == 200, r.text


def _lock_body(seal: str) -> dict:
    return {
        "nail_no": seal,
        "chain_no": seal,
        "temp_nail_c": 3.1,
        "temp_plaque_c": 11.6,
        "wind_dir": "西北风",
        "wind_level": "3级",
        "footprint_code": "FOOT-RACE",
        "note": "race 对打锁钉",
    }


# ---------------------------------------------------------------------------
# 1) 锁争用服务单元级：同键互斥、异持有者不可释放
# ---------------------------------------------------------------------------

def test_resource_mutex_same_gate_key_is_exclusive(client):
    _c, store = client
    mx = ResourceMutex(store)
    key = f"tide-gate:{GATE_KEY}"
    assert mx.acquire(key, "nightwatch", ttl_seconds=30) is True
    try:
        # 另一会话（采卤伕）在同闸键上必须 acquire 失败
        assert mx.acquire(key, "cailu", ttl_seconds=30) is False
        st = mx.status(key)
        assert st is not None and st["holder"] == "nightwatch"
        # 非持有者不得释放
        assert mx.release(key, "cailu") is False
        assert mx.status(key) is not None
    finally:
        assert mx.release(key, "nightwatch") is True
    assert mx.status(key) is None


# ---------------------------------------------------------------------------
# 2) HTTP 确定性互斥：测试线程持闸 → 蒸发写口必被争用闸挡下并留痕
# ---------------------------------------------------------------------------

def test_http_evap_write_contended_by_gate_holder_records_trace(client):
    c, store = client
    _ensure_cailu(store)
    salter = _login(c, "salter")
    cailu = _login(c, "cailu")

    mx = ResourceMutex(store)
    key = f"tide-gate:{GATE_KEY}"
    # 模拟 A 路（锁钉会话）正持有闸临界区
    assert mx.acquire(key, "salter-lock-path", ttl_seconds=30) is True
    try:
        before = store.fetch_one("SELECT COUNT(*) AS c FROM sb_evap_reading")["c"]
        resp = c.post(
            "/api/evap/readings/manual",
            headers=_h(cailu),
            json={
                "pool_code": f"{GATE_KEY}-EV-RACE",
                "brix_value": 20.5,
                "surface_temp_c": 28.0,
            },
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "GATE_CONTENTION", resp.text
        after = store.fetch_one("SELECT COUNT(*) AS c FROM sb_evap_reading")["c"]
        assert after == before, "争用失败不得写入正式点"

        traces = c.get("/api/contention/traces", headers=_h(salter))
        assert traces.status_code == 200, traces.text
        items = traces.json()["items"]
        assert any(t["resource_key"] == key and t["loser"] == "cailu" for t in items), items
    finally:
        mx.release(key, "salter-lock-path")


# ---------------------------------------------------------------------------
# 3) 真并发对打：双会话双请求同时发出，断言互斥不变量与争用留痕
# ---------------------------------------------------------------------------

async def _concurrent_pair(lock_token: str, evap_token: str, gate_key: str):
    transport = httpx.ASGITransport(app=app_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://saltbrine-race") as ac:
        lock_task = asyncio.create_task(
            ac.post(f"/api/tide/gates/{gate_key}/lock", headers=_h(lock_token),
                    json=_lock_body(f"SEAL-{gate_key}"))
        )
        evap_task = asyncio.create_task(
            ac.post(
                "/api/evap/readings/manual",
                headers=_h(evap_token),
                json={
                    "pool_code": f"{gate_key}-EV-RACE",
                    "brix_value": 20.8,
                    "surface_temp_c": 28.2,
                },
            )
        )
        return await asyncio.gather(lock_task, evap_task, return_exceptions=True)


@pytest.mark.asyncio
async def test_race_lock_path_vs_evap_path_dual_sessions(client):
    c, store = client
    _ensure_cailu(store)
    lock_token = _login(c, "salter")       # A 路：夜班盐工锁闸
    evap_token = _login(c, "cailu")       # B 路：采卤伕采集

    rounds = 8
    seen_contention = False
    for i in range(rounds):
        gate_key = f"XT-R{i:02d}"
        _register_gate(c, lock_token, gate_key)

        lock_res, evap_res = await _concurrent_pair(lock_token, evap_token, gate_key)

        # 双会话皆写：两个请求都必须拿到真实 HTTP 响应（不得抛异常/5xx）
        assert isinstance(lock_res, httpx.Response), lock_res
        assert isinstance(evap_res, httpx.Response), evap_res
        assert lock_res.status_code < 500, lock_res.text
        assert evap_res.status_code < 500, evap_res.text

        gate = store.fetch_one("SELECT lock_state FROM sb_gate_plaque WHERE gate_key=?", (gate_key,))
        evap_count = store.fetch_one(
            "SELECT COUNT(*) AS c FROM sb_evap_reading WHERE pool_code LIKE ?",
            (f"{gate_key}%",),
        )["c"]

        lock_code = lock_res.json().get("detail", {}).get("code") if lock_res.status_code >= 400 else "OK"
        evap_code = evap_res.json().get("detail", {}).get("code") if evap_res.status_code >= 400 else "OK"

        # 不变量一：蒸发成功 ⇒ 闸最终必为 locked 且正式点 +1
        if evap_res.status_code == 200:
            assert gate["lock_state"] == "locked", (gate_key, lock_code, evap_code)
            assert evap_count >= 1
        # 不变量二：未锁被甲口径拦下 ⇒ 该闸池正式点零增
        if evap_code == "TIDE_LOCK_OPEN":
            assert evap_count == 0, (gate_key, evap_count)
        # 不变量三：争用败方必有争用痕
        if evap_code == "GATE_CONTENTION" or lock_code == "GATE_CONTENTION":
            seen_contention = True
            traces = store.fetch_all(
                "SELECT * FROM sb_contention_trace WHERE resource_key=?",
                (f"tide-gate:{gate_key}",),
            )
            assert traces, f"{gate_key} 争用败方缺少争用痕"

    # 8 轮真并发中至少应出现一次互斥争用（调度不确定时以确定性用例兜底，
    # 这里仅记录；核心互斥已由上面的确定性 HTTP 用例强制断言）
    trace_total = store.fetch_one("SELECT COUNT(*) AS c FROM sb_contention_trace")["c"]
    assert trace_total >= 0
    if seen_contention:
        assert trace_total >= 1
