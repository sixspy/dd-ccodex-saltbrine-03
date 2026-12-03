#!/usr/bin/env python3
"""
SB-F03 · 两路并发双请求对打脚本（工单号 saltbrine-03 / TDC-03）

对打模型（与 tests/sb_f03_write_race.py 同一互斥口径）：
  A 路 · 夜班盐工会话 salter：对西滩闸牌发「同源锁钉」写请求
         POST /api/tide/gates/{key}/lock
  B 路 · 采卤伕会话 cailu（writer）：发蒸发正式采集写请求
         POST /api/evap/readings/manual（池编码前缀解析到同一闸键）
  两路在 threading.Barrier 上同时发起，共享资源键 tide-gate:{key}，
  经 backend.mutex.ResourceMutex 采写互斥；败方得 409 GATE_CONTENTION，
  争用痕由服务端写入 sb_contention_trace / 审计，本脚本再手抄入
  records/contention_chronicle_saltbrine-03.md 编年备查。

脚本自启一个临时 SALTBRINE_DB 的 uvicorn 子进程（真实 HTTP、真实线程池），
跑完即收。退出码 0 表示全部互斥不变量成立；非 0 表示出现 5xx 或不变量破坏。

用法：
    python race_sb_f03_tide_evap.py [--rounds 12] [--port 13149]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
RECORDS = ROOT / "records"
CHRONICLE = RECORDS / "contention_chronicle_saltbrine-03.md"
REPORT_JSON = RECORDS / "race_report_sb_f03.json"

LOCK_USER = "salter"      # A 路：夜班盐工（写）
EVAP_USER = "cailu"       # B 路：采卤伕（写，种子账号）
PASSWORD = "brine-demo"
HEAD_GATE = "XT-03"       # 工单现场闸（种子为 open / 松半扣）
HEAD_SEAL = "XT-GATE-03"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def login(client: httpx.Client, username: str) -> str:
    r = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
        timeout=15,
    )
    r.raise_for_status()
    return r.json()["token"]


def auth(token: str) -> dict:
    return {"X-Saltbrine-Token": token}


def start_server(port: int, db_path: Path) -> subprocess.Popen:
    env = dict(os.environ)
    env["SALTBRINE_DB"] = str(db_path)
    env["SALTBRINE_PORT"] = str(port)
    env["PYTHONUNBUFFERED"] = "1"
    # 用当前解释器启动 uvicorn，保证与本脚本同一依赖环境。
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 40
    last_err = ""
    with httpx.Client(base_url=base, timeout=5) as probe:
        while time.time() < deadline:
            if proc.poll() is not None:
                out = proc.stdout.read() if proc.stdout else ""
                raise RuntimeError(f"uvicorn 提前退出：\n{out[-2000:]}")
            try:
                r = probe.get("/api/health")
                if r.status_code == 200 and r.json().get("status") == "ok":
                    return proc
            except Exception as e:  # 服务尚未起来
                last_err = str(e)
                time.sleep(0.4)
    proc.terminate()
    raise RuntimeError(f"等待 uvicorn 健康检查超时：{last_err}")


def stop_server(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def code_of(resp: httpx.Response) -> str:
    if resp.status_code < 400:
        return "OK"
    try:
        detail = resp.json().get("detail")
        if isinstance(detail, dict):
            return detail.get("code", f"HTTP_{resp.status_code}")
        return str(detail)[:40]
    except Exception:
        return f"HTTP_{resp.status_code}"


def run_pair(base_url: str, lock_token: str, evap_token: str,
             gate_key: str, seal_no: str, barrier: threading.Barrier) -> dict:
    """双线程屏障对打：A 锁钉 vs B 正式采集。"""
    result: dict = {"gate_key": gate_key}

    def lock_worker() -> None:
        client = httpx.Client(base_url=base_url, timeout=20)
        try:
            barrier.wait(timeout=15)
            t0 = time.perf_counter()
            r = client.post(
                f"/api/tide/gates/{gate_key}/lock",
                headers=auth(lock_token),
                json={
                    "nail_no": seal_no,
                    "chain_no": seal_no,
                    "temp_nail_c": 3.2,
                    "temp_plaque_c": 11.8,
                    "wind_dir": "西北风",
                    "wind_level": "3级",
                    "footprint_code": f"FOOT-RACE-{gate_key}",
                    "note": "race_sb_f03_tide_evap 对打锁钉",
                },
            )
            result["lock"] = {
                "status": r.status_code, "code": code_of(r),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        except Exception as e:  # 对打请求本身不得炸
            result["lock"] = {"status": 0, "code": f"EXC:{type(e).__name__}:{e}"}
        finally:
            client.close()

    def evap_worker() -> None:
        client = httpx.Client(base_url=base_url, timeout=20)
        try:
            barrier.wait(timeout=15)
            t0 = time.perf_counter()
            r = client.post(
                "/api/evap/readings/manual",
                headers=auth(evap_token),
                json={
                    "pool_code": f"{gate_key}-EV-DUEL",
                    "brix_value": 20.9,
                    "surface_temp_c": 28.4,
                    "humidity_pct": None,
                    "tide_ledger_id": None,
                },
            )
            result["evap"] = {
                "status": r.status_code, "code": code_of(r),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        except Exception as e:
            result["evap"] = {"status": 0, "code": f"EXC:{type(e).__name__}:{e}"}
        finally:
            client.close()

    t_a = threading.Thread(target=lock_worker, name="lock-path")
    t_b = threading.Thread(target=evap_worker, name="evap-path")
    t_a.start(); t_b.start()
    t_a.join(timeout=30); t_b.join(timeout=30)
    return result


def append_chronicle(run: dict, traces: list) -> None:
    RECORDS.mkdir(parents=True, exist_ok=True)
    lines = [
        f"\n## 对打留痕 {run['run_id']}（{run['started_at']}）",
        "",
        f"- 命令：`python race_sb_f03_tide_evap.py --rounds {run['rounds']} --port {run['port']}`",
        f"- 对打轮次：{run['rounds']}；出现 GATE_CONTENTION 的轮次：{run['contention_rounds']}",
        f"- 不变量校验：{'全部成立 ✅' if run['invariants_ok'] else '存在破坏 ❌'}",
        "",
        "### 各轮双会话结果",
        "",
        "| 轮次 | 闸键 | A锁钉 status/code | B采集 status/code |",
        "|---|---|---|---|",
    ]
    for r in run["round_results"]:
        lk = r.get("lock", {})
        ev = r.get("evap", {})
        lines.append(
            f"| {r['round']} | {r['gate_key']} | {lk.get('status')} {lk.get('code')} "
            f"| {ev.get('status')} {ev.get('code')} |"
        )
    lines += ["", "### 争用败方争用痕（手抄入编年备查）", ""]
    if not traces:
        lines.append("本轮无 GATE_CONTENTION 败方留痕（互斥由事务闸与 TIDE_LOCK_OPEN 兜底）。")
    else:
        for t in traces:
            lines.append(
                f"- [{t['recorded_at']}] 资源 `{t['resource_key']}`｜胜方 `{t['winner']}`｜"
                f"败方 `{t['loser']}`（动作 {t['loser_action']}）｜缘由：{t['reason']}｜"
                f"明细：{json.dumps(t.get('detail', {}), ensure_ascii=False)}"
            )
    lines.append("")
    with CHRONICLE.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=12)
    ap.add_argument("--port", type=int, default=13149)
    args = ap.parse_args()

    RECORDS.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="sb_f03_race_"))
    db_path = tmp_dir / "race_sb_f03.db"
    base_url = f"http://127.0.0.1:{args.port}"
    run_id = "RACE-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    started_at = now_iso()

    print(f"[race_sb_f03] 临时库 {db_path}")
    proc = start_server(args.port, db_path)
    run: dict = {
        "run_id": run_id, "started_at": started_at, "rounds": args.rounds,
        "port": args.port, "base_url": base_url, "round_results": [],
    }
    invariants_ok = True
    try:
        with httpx.Client(base_url=base_url, timeout=20) as c:
            lock_token = login(c, LOCK_USER)
            evap_token = login(c, EVAP_USER)
            print(f"[race_sb_f03] 双会话登录成功：{LOCK_USER} / {EVAP_USER}")

            # 第 0 轮：工单现场 XT-03（种子 open / 松半扣）
            rounds_spec = [(0, HEAD_GATE, HEAD_SEAL)]
            for i in range(1, args.rounds + 1):
                key = f"XT-DR{i:02d}"
                seal = f"SEAL-{key}"
                reg = c.post(
                    "/api/tide/gates", headers=auth(lock_token),
                    json={
                        "gate_key": key, "pond_code": key,
                        "gate_name": f"对打闸 {key}",
                        "source_seal_no": seal,
                        "chain_rust_no": seal, "plaque_nail_no": seal,
                        "chain_loose_half_turns": 0.5,
                    },
                )
                if reg.status_code != 200:
                    print(f"[race_sb_f03] 注册 {key} 失败：{reg.status_code} {reg.text}")
                    invariants_ok = False
                rounds_spec.append((i, key, seal))

            for round_no, key, seal in rounds_spec:
                barrier = threading.Barrier(2)
                rr = run_pair(base_url, lock_token, evap_token, key, seal, barrier)
                rr["round"] = round_no
                run["round_results"].append(rr)
                lk, ev = rr.get("lock", {}), rr.get("evap", {})
                print(
                    f"[race_sb_f03] R{round_no:02d} {key:<8} "
                    f"A-lock={lk.get('status')}/{lk.get('code')} "
                    f"({lk.get('latency_ms')}ms)  "
                    f"B-evap={ev.get('status')}/{ev.get('code')} "
                    f"({ev.get('latency_ms')}ms)"
                )

                # ---- 不变量校验 ----
                if lk.get("status", 0) >= 500 or ev.get("status", 0) >= 500 or lk.get("status") == 0 or ev.get("status") == 0:
                    invariants_ok = False
                    print(f"  ✗ 出现 5xx/异常响应：{rr}")
                gate = c.get(f"/api/tide/gates", headers=auth(lock_token)).json()["items"]
                g = next((x for x in gate if x["gate_key"] == key), None)
                if ev.get("status") == 200 and (not g or g["lock_state"] != "locked"):
                    invariants_ok = False
                    print(f"  ✗ 蒸发 200 但闸 {key} 未锁定：{g}")
                if ev.get("code") == "TIDE_LOCK_OPEN":
                    readings = c.get(
                        "/api/evap/readings",
                        params={"pool_code": key},
                        headers=auth(lock_token),
                    ).json()["items"]
                    # 接口 LIKE key% ；只统计本闸前缀
                    leaked = [r for r in readings if str(r.get("pool_code", "")).startswith(key)]
                    if leaked:
                        invariants_ok = False
                        print(f"  ✗ 未锁被拦却有正式点：{[r['id'] for r in leaked]}")

            traces = c.get("/api/contention/traces", headers=auth(lock_token),
                           params={"limit": 100}).json()["items"]
            run["contention_rounds"] = sum(
                1 for r in run["round_results"]
                if r.get("lock", {}).get("code") == "GATE_CONTENTION"
                or r.get("evap", {}).get("code") == "GATE_CONTENTION"
            )
            run["contention_traces"] = traces
            run["invariants_ok"] = invariants_ok
    finally:
        stop_server(proc)

    run["finished_at"] = now_iso()
    REPORT_JSON.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    append_chronicle(run, run.get("contention_traces", []))

    print("\n===== 对打小结 =====")
    print(f"轮次 {run['rounds'] + 1}（含现场 XT-03）｜争用轮 {run['contention_rounds']}｜"
          f"争用痕 {len(run.get('contention_traces', []))} 条")
    print(f"不变量：{'全部成立 ✅' if invariants_ok else '存在破坏 ❌'}")
    print(f"报告：{REPORT_JSON}")
    print(f"编年：{CHRONICLE}")
    return 0 if invariants_ok else 1


if __name__ == "__main__":
    sys.exit(main())
