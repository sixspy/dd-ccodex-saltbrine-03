"""盐田晒卤结晶台 · SQLite 持久层。"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

_SCHEMA_VERSION = 4
_THREAD_LOCAL = threading.local()

DEFAULT_DB_ENV = "SALTBRINE_DB"


def resolve_db_path() -> str:
    override = os.environ.get(DEFAULT_DB_ENV)
    if override:
        return override
    root = Path(__file__).resolve().parent.parent
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return str(data_dir / "saltbrine.db")


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


class SaltbrineStore:
    """封装库连接、迁移与通用查询。"""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or resolve_db_path()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._ensure_schema()

    def connection(self) -> sqlite3.Connection:
        cached_path = getattr(_THREAD_LOCAL, "conn_path", None)
        conn = getattr(_THREAD_LOCAL, "conn", None)
        if conn is None or cached_path != self.db_path:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            _THREAD_LOCAL.conn = _connect(self.db_path)
            _THREAD_LOCAL.conn_path = self.db_path
        return _THREAD_LOCAL.conn

    @contextmanager
    def transaction(self, immediate: bool = False):
        conn = self.connection()
        with self._lock:
            try:
                # 甲口径要求核验与写入处于同一写事务：显式 BEGIN IMMEDIATE，
                # 使锁态/身份 SELECT 与后续 INSERT 共享同一事务快照并立即取得写锁
                # （跨进程/多 worker 下同样成立；单进程内另有 RLock 串行化）。
                if immediate and not conn.in_transaction:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def _ensure_schema(self) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sb_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            row = conn.execute("SELECT value FROM sb_meta WHERE key='schema_version'").fetchone()
            current = int(row["value"]) if row else 0
            if current < _SCHEMA_VERSION:
                self._apply_migrations(conn, current)

    def _apply_migrations(self, conn: sqlite3.Connection, from_ver: int) -> None:
        if from_ver < 1:
            conn.executescript(
                """
                CREATE TABLE sb_operator (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('writer','viewer')),
                    display_name TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE sb_tide_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pond_code TEXT NOT NULL,
                    tide_date TEXT NOT NULL,
                    inflow_cubic REAL NOT NULL,
                    salinity_start REAL NOT NULL,
                    salinity_end REAL NOT NULL,
                    recorder TEXT NOT NULL,
                    note TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE sb_evap_reading (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pool_code TEXT NOT NULL,
                    sampled_at TEXT NOT NULL,
                    brix_value REAL NOT NULL,
                    surface_temp_c REAL NOT NULL,
                    humidity_pct REAL,
                    refract_source TEXT NOT NULL DEFAULT 'manual',
                    operator_name TEXT NOT NULL,
                    tide_ledger_id INTEGER,
                    humidity_source TEXT NOT NULL DEFAULT 'manual',
                    FOREIGN KEY(tide_ledger_id) REFERENCES sb_tide_ledger(id)
                );
                CREATE TABLE sb_brine_seal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    seal_code TEXT NOT NULL UNIQUE,
                    evap_reading_id INTEGER NOT NULL,
                    sealed_at TEXT NOT NULL,
                    sealed_brix REAL NOT NULL,
                    witness TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'sealed'
                        CHECK(status IN ('sealed','void')),
                    FOREIGN KEY(evap_reading_id) REFERENCES sb_evap_reading(id)
                );
                CREATE TABLE sb_crystal_grade (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cert_code TEXT NOT NULL UNIQUE,
                    brine_seal_id INTEGER NOT NULL,
                    grade_class TEXT NOT NULL,
                    net_ton REAL NOT NULL,
                    moisture_pct REAL NOT NULL,
                    issued_at TEXT NOT NULL,
                    issuer TEXT NOT NULL,
                    qualified INTEGER NOT NULL DEFAULT 0,
                    voided INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(brine_seal_id) REFERENCES sb_brine_seal(id)
                );
                CREATE TABLE sb_salt_mound (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mound_code TEXT NOT NULL UNIQUE,
                    yard_slot TEXT NOT NULL,
                    grade_cert_id INTEGER NOT NULL,
                    stacked_ton REAL NOT NULL,
                    remain_ton REAL NOT NULL,
                    stacked_at TEXT NOT NULL,
                    stacker TEXT NOT NULL,
                    FOREIGN KEY(grade_cert_id) REFERENCES sb_crystal_grade(id)
                );
                CREATE TABLE sb_shipment (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ship_code TEXT NOT NULL UNIQUE,
                    mound_id INTEGER NOT NULL,
                    grade_cert_id INTEGER NOT NULL,
                    ship_ton REAL NOT NULL,
                    consignee TEXT NOT NULL,
                    shipped_at TEXT NOT NULL,
                    dispatcher TEXT NOT NULL,
                    FOREIGN KEY(mound_id) REFERENCES sb_salt_mound(id),
                    FOREIGN KEY(grade_cert_id) REFERENCES sb_crystal_grade(id)
                );
                CREATE TABLE sb_resource_lock (
                    resource_key TEXT PRIMARY KEY,
                    holder TEXT NOT NULL,
                    acquired_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE INDEX idx_tide_pond ON sb_tide_ledger(pond_code, tide_date);
                CREATE INDEX idx_evap_pool ON sb_evap_reading(pool_code, sampled_at);
                CREATE INDEX idx_seal_evap ON sb_brine_seal(evap_reading_id);
                CREATE INDEX idx_grade_seal ON sb_crystal_grade(brine_seal_id);
                CREATE INDEX idx_mound_cert ON sb_salt_mound(grade_cert_id);
                CREATE INDEX idx_ship_mound ON sb_shipment(mound_id);
                """
            )
        if from_ver < 3:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(sb_evap_reading)").fetchall()]
            if "humidity_source" not in cols:
                conn.execute(
                    "ALTER TABLE sb_evap_reading ADD COLUMN humidity_source TEXT NOT NULL DEFAULT 'manual'"
                )
        if from_ver < 4:
            # SB-F03（saltbrine-03 / TDC-03）：西滩闸链与池账木牌锁钉同源台账。
            # 锁态是蒸发采集写口的唯一同源依据，禁止口述锁态代签。
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sb_gate_plaque (
                    gate_key TEXT PRIMARY KEY,
                    pond_code TEXT NOT NULL UNIQUE,
                    gate_name TEXT NOT NULL,
                    source_seal_no TEXT NOT NULL,
                    chain_rust_no TEXT NOT NULL,
                    plaque_nail_no TEXT NOT NULL,
                    chain_loose_half_turns REAL NOT NULL DEFAULT 0,
                    lock_state TEXT NOT NULL DEFAULT 'open'
                        CHECK(lock_state IN ('open','locked')),
                    nail_temp_c REAL,
                    plaque_temp_c REAL,
                    temp_diff_c REAL,
                    wind_dir TEXT NOT NULL DEFAULT '',
                    wind_level TEXT NOT NULL DEFAULT '',
                    footprint_code TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    locked_by TEXT,
                    locked_at TEXT,
                    opened_by TEXT,
                    opened_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sb_gate_verify (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    gate_key TEXT NOT NULL,
                    round INTEGER NOT NULL CHECK(round IN (1,2)),
                    chain_rust_no_seen TEXT NOT NULL,
                    plaque_nail_no_seen TEXT NOT NULL,
                    matched INTEGER NOT NULL,
                    checker TEXT NOT NULL,
                    checker_username TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    checked_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sb_contention_trace (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    resource_key TEXT NOT NULL,
                    winner TEXT NOT NULL,
                    loser TEXT NOT NULL,
                    loser_action TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    detail_json TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_gate_verify_gate
                    ON sb_gate_verify(gate_key, round);
                CREATE INDEX IF NOT EXISTS idx_contention_resource
                    ON sb_contention_trace(resource_key, id);
                """
            )
            # D1 修复：旧 v3 库升级时启动种子因 operator 非空被跳过，必须在迁移内
            # 幂等回填 F03 闸牌台账，否则 resolve_gate 为空会静默放行未锁写入。
            self._backfill_f03_gate_plaques(conn)
        if from_ver < 2:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sb_audit_trail (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action TEXT NOT NULL,
                    entity TEXT NOT NULL,
                    entity_id INTEGER,
                    actor TEXT NOT NULL,
                    detail_json TEXT NOT NULL,
                    logged_at TEXT NOT NULL
                );
                """
            )
        conn.execute(
            "INSERT OR REPLACE INTO sb_meta(key, value) VALUES('schema_version', ?)",
            (str(_SCHEMA_VERSION),),
        )

    def _backfill_f03_gate_plaques(self, conn: sqlite3.Connection) -> int:
        """v4 升级回填：从 ``fixtures/seed.json`` 幂等补建 F03 闸牌同源台账。

        旧 v3 库（既有 Docker 命名卷 / 历史 data 库）升级到本版时，``on_startup``
        的整包种子会因 ``sb_operator`` 非空而跳过；若 v4 迁移只建表不回填，
        ``TideLockFlow.resolve_gate`` 查无闸牌便会跳过写口闸，主链路在升级库上
        静默失效（复审 D1）。这里以 ``gate_key`` 为键 ``INSERT OR IGNORE``，
        不覆盖已存在闸牌的运行态（如已锁定）。
        """
        seed_path = Path(__file__).resolve().parent.parent / "fixtures" / "seed.json"
        if not seed_path.is_file():
            return 0
        try:
            payload = json.loads(seed_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return 0
        n = 0
        for row in payload.get("gate_plaques", []):
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO sb_gate_plaque(
                    gate_key, pond_code, gate_name, source_seal_no,
                    chain_rust_no, plaque_nail_no, chain_loose_half_turns,
                    lock_state, nail_temp_c, plaque_temp_c, temp_diff_c,
                    wind_dir, wind_level, footprint_code, note,
                    locked_by, locked_at, opened_by, opened_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    row["gate_key"],
                    row["pond_code"],
                    row.get("gate_name", row["gate_key"]),
                    row["source_seal_no"],
                    row.get("chain_rust_no", row["source_seal_no"]),
                    row.get("plaque_nail_no", row["source_seal_no"]),
                    row.get("chain_loose_half_turns", 0.0),
                    row.get("lock_state", "open"),
                    row.get("nail_temp_c"),
                    row.get("plaque_temp_c"),
                    row.get("temp_diff_c"),
                    row.get("wind_dir", ""),
                    row.get("wind_level", ""),
                    row.get("footprint_code", ""),
                    row.get("note", ""),
                    row.get("locked_by"),
                    row.get("locked_at"),
                    row.get("opened_by"),
                    row.get("opened_at"),
                    row.get("updated_at", self.now_iso()),
                ),
            )
            n += int(cur.rowcount or 0)
        return n

    def now_iso(self) -> str:
        return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"

    def audit(self, action: str, entity: str, entity_id: Optional[int], actor: str, detail: Dict[str, Any]) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sb_audit_trail(action, entity, entity_id, actor, detail_json, logged_at)
                VALUES (?,?,?,?,?,?)
                """,
                (action, entity, entity_id, actor, json.dumps(detail, ensure_ascii=False), self.now_iso()),
            )

    def fetch_all(self, sql: str, params: Tuple = ()) -> List[Dict[str, Any]]:
        cur = self.connection().execute(sql, params)
        return [dict(row) for row in cur.fetchall()]

    def fetch_one(self, sql: str, params: Tuple = ()) -> Optional[Dict[str, Any]]:
        row = self.connection().execute(sql, params).fetchone()
        return dict(row) if row else None

    def execute(self, sql: str, params: Tuple = ()) -> int:
        with self.transaction() as conn:
            cur = conn.execute(sql, params)
            return int(cur.lastrowid or 0)

    def load_seed_file(self, seed_path: Path) -> Dict[str, int]:
        if not seed_path.is_file():
            return {"skipped": 1}
        payload = json.loads(seed_path.read_text(encoding="utf-8"))
        counts: Dict[str, int] = {}
        with self.transaction() as conn:
            op_count = self._seed_operators(conn, payload.get("operators", []))
            counts["operators"] = op_count
            tide_count = self._seed_tide(conn, payload.get("tide_ledgers", []))
            counts["tide_ledgers"] = tide_count
            evap_count = self._seed_evap(conn, payload.get("evap_readings", []))
            counts["evap_readings"] = evap_count
            seal_count = self._seed_seal(conn, payload.get("brine_seals", []))
            counts["brine_seals"] = seal_count
            grade_count = self._seed_grade(conn, payload.get("crystal_grades", []))
            counts["crystal_grades"] = grade_count
            mound_count = self._seed_mound(conn, payload.get("salt_mounds", []))
            counts["salt_mounds"] = mound_count
            ship_count = self._seed_ship(conn, payload.get("shipments", []))
            counts["shipments"] = ship_count
            gate_count = self._seed_gate_plaques(conn, payload.get("gate_plaques", []))
            counts["gate_plaques"] = gate_count
        return counts

    def _seed_gate_plaques(self, conn: sqlite3.Connection, rows: Iterable[Dict]) -> int:
        n = 0
        for row in rows:
            exists = conn.execute(
                "SELECT 1 FROM sb_gate_plaque WHERE gate_key=?",
                (row["gate_key"],),
            ).fetchone()
            if exists:
                continue
            conn.execute(
                """
                INSERT INTO sb_gate_plaque(
                    gate_key, pond_code, gate_name, source_seal_no,
                    chain_rust_no, plaque_nail_no, chain_loose_half_turns,
                    lock_state, nail_temp_c, plaque_temp_c, temp_diff_c,
                    wind_dir, wind_level, footprint_code, note,
                    locked_by, locked_at, opened_by, opened_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    row["gate_key"],
                    row["pond_code"],
                    row.get("gate_name", row["gate_key"]),
                    row["source_seal_no"],
                    row.get("chain_rust_no", row["source_seal_no"]),
                    row.get("plaque_nail_no", row["source_seal_no"]),
                    row.get("chain_loose_half_turns", 0.0),
                    row.get("lock_state", "open"),
                    row.get("nail_temp_c"),
                    row.get("plaque_temp_c"),
                    row.get("temp_diff_c"),
                    row.get("wind_dir", ""),
                    row.get("wind_level", ""),
                    row.get("footprint_code", ""),
                    row.get("note", ""),
                    row.get("locked_by"),
                    row.get("locked_at"),
                    row.get("opened_by"),
                    row.get("opened_at"),
                    row.get("updated_at", self.now_iso()),
                ),
            )
            n += 1
        return n

    def _seed_operators(self, conn: sqlite3.Connection, rows: Iterable[Dict]) -> int:
        n = 0
        for row in rows:
            exists = conn.execute(
                "SELECT 1 FROM sb_operator WHERE username=?",
                (row["username"],),
            ).fetchone()
            if exists:
                continue
            conn.execute(
                """
                INSERT INTO sb_operator(username, password_hash, role, display_name, active)
                VALUES (?,?,?,?,1)
                """,
                (
                    row["username"],
                    row["password_hash"],
                    row.get("role", "writer"),
                    row.get("display_name", row["username"]),
                ),
            )
            n += 1
        return n

    def _seed_tide(self, conn: sqlite3.Connection, rows: Iterable[Dict]) -> int:
        n = 0
        for row in rows:
            conn.execute(
                """
                INSERT INTO sb_tide_ledger(
                    pond_code, tide_date, inflow_cubic, salinity_start, salinity_end,
                    recorder, note, created_at
                ) VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    row["pond_code"],
                    row["tide_date"],
                    row["inflow_cubic"],
                    row["salinity_start"],
                    row["salinity_end"],
                    row["recorder"],
                    row.get("note", ""),
                    row.get("created_at", self.now_iso()),
                ),
            )
            n += 1
        return n

    def _seed_evap(self, conn: sqlite3.Connection, rows: Iterable[Dict]) -> int:
        n = 0
        for row in rows:
            conn.execute(
                """
                INSERT INTO sb_evap_reading(
                    pool_code, sampled_at, brix_value, surface_temp_c, humidity_pct,
                    refract_source, operator_name, tide_ledger_id, humidity_source
                ) VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    row["pool_code"],
                    row["sampled_at"],
                    row["brix_value"],
                    row["surface_temp_c"],
                    row.get("humidity_pct"),
                    row.get("refract_source", "manual"),
                    row["operator_name"],
                    row.get("tide_ledger_id"),
                    row.get("humidity_source", "manual"),
                ),
            )
            n += 1
        return n

    def _seed_seal(self, conn: sqlite3.Connection, rows: Iterable[Dict]) -> int:
        n = 0
        for row in rows:
            conn.execute(
                """
                INSERT INTO sb_brine_seal(
                    seal_code, evap_reading_id, sealed_at, sealed_brix, witness, status
                ) VALUES (?,?,?,?,?,?)
                """,
                (
                    row["seal_code"],
                    row["evap_reading_id"],
                    row["sealed_at"],
                    row["sealed_brix"],
                    row["witness"],
                    row.get("status", "sealed"),
                ),
            )
            n += 1
        return n

    def _seed_grade(self, conn: sqlite3.Connection, rows: Iterable[Dict]) -> int:
        n = 0
        for row in rows:
            conn.execute(
                """
                INSERT INTO sb_crystal_grade(
                    cert_code, brine_seal_id, grade_class, net_ton, moisture_pct,
                    issued_at, issuer, qualified, voided
                ) VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    row["cert_code"],
                    row["brine_seal_id"],
                    row["grade_class"],
                    row["net_ton"],
                    row["moisture_pct"],
                    row["issued_at"],
                    row["issuer"],
                    1 if row.get("qualified") else 0,
                    1 if row.get("voided") else 0,
                ),
            )
            n += 1
        return n

    def _seed_mound(self, conn: sqlite3.Connection, rows: Iterable[Dict]) -> int:
        n = 0
        for row in rows:
            conn.execute(
                """
                INSERT INTO sb_salt_mound(
                    mound_code, yard_slot, grade_cert_id, stacked_ton, remain_ton,
                    stacked_at, stacker
                ) VALUES (?,?,?,?,?,?,?)
                """,
                (
                    row["mound_code"],
                    row["yard_slot"],
                    row["grade_cert_id"],
                    row["stacked_ton"],
                    row["remain_ton"],
                    row["stacked_at"],
                    row["stacker"],
                ),
            )
            n += 1
        return n

    def _seed_ship(self, conn: sqlite3.Connection, rows: Iterable[Dict]) -> int:
        n = 0
        for row in rows:
            conn.execute(
                """
                INSERT INTO sb_shipment(
                    ship_code, mound_id, grade_cert_id, ship_ton, consignee,
                    shipped_at, dispatcher
                ) VALUES (?,?,?,?,?,?,?)
                """,
                (
                    row["ship_code"],
                    row["mound_id"],
                    row["grade_cert_id"],
                    row["ship_ton"],
                    row["consignee"],
                    row["shipped_at"],
                    row["dispatcher"],
                ),
            )
            n += 1
        return n

    def reset_for_tests(self) -> None:
        conn = getattr(_THREAD_LOCAL, "conn", None)
        if conn is not None:
            conn.close()
        _THREAD_LOCAL.conn = None
        _THREAD_LOCAL.conn_path = None
        if os.path.isfile(self.db_path):
            os.remove(self.db_path)
        self._ensure_schema()


_GLOBAL: Optional[SaltbrineStore] = None


def get_store() -> SaltbrineStore:
    global _GLOBAL
    if _GLOBAL is None:
        _GLOBAL = SaltbrineStore()
    return _GLOBAL


def set_store(store: SaltbrineStore) -> None:
    global _GLOBAL
    _GLOBAL = store