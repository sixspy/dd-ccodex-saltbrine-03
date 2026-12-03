"""蒸发池卤度采集。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.humidity_stub import get_humidity_stub
from backend.identity import OperatorProfile
from backend.policy import BrinePolicy, PolicyViolation
from backend.refract_stub import get_refract_stub
from backend.tide_lock_flow import TideLockFlow
from backend.bindings import StoreBindingMixin
from backend.store import SaltbrineStore


class EvaporateReadingFlow(StoreBindingMixin):
    def __init__(self, store: Optional[SaltbrineStore] = None, policy: Optional[BrinePolicy] = None) -> None:
        super().__init__(store)
        self._policy_override = policy

    @property
    def policy(self) -> BrinePolicy:
        if self._policy_override is not None:
            return self._policy_override
        return BrinePolicy(self.store)

    @property
    def tide_locks(self) -> TideLockFlow:
        return TideLockFlow(self.store)

    def list_readings(self, pool_code: Optional[str] = None, limit: int = 80) -> List[Dict[str, Any]]:
        if pool_code:
            return self.store.fetch_all(
                """
                SELECT e.*, t.pond_code AS tide_pond
                FROM sb_evap_reading e
                LEFT JOIN sb_tide_ledger t ON t.id=e.tide_ledger_id
                WHERE e.pool_code LIKE ?
                ORDER BY e.sampled_at DESC LIMIT ?
                """,
                (f"{pool_code}%", limit),
            )
        return self.store.fetch_all(
            """
            SELECT e.*, t.pond_code AS tide_pond
            FROM sb_evap_reading e
            LEFT JOIN sb_tide_ledger t ON t.id=e.tide_ledger_id
            ORDER BY e.sampled_at DESC LIMIT ?
            """,
            (limit,),
        )

    def get_reading(self, reading_id: int) -> Optional[Dict[str, Any]]:
        return self.store.fetch_one(
            """
            SELECT e.*, t.pond_code AS tide_pond
            FROM sb_evap_reading e
            LEFT JOIN sb_tide_ledger t ON t.id=e.tide_ledger_id
            WHERE e.id=?
            """,
            (reading_id,),
        )

    def _commit_formal_reading(
        self,
        actor: OperatorProfile,
        pool_code: str,
        brix_value: float,
        surface_temp_c: float,
        humidity_pct: Optional[float],
        refract_source: str,
        tide_ledger_id: Optional[int],
        humidity_source: str,
        audit_action: str,
        audit_detail: Dict[str, Any],
    ) -> Dict[str, Any]:
        """甲口径唯一正式落笔路径。

        解析西滩闸链/池账木牌同源锁态 → 取 ``tide-gate:{key}`` 采写互斥 →
        在【同一个数据库事务】内复核写身份与锁态，随后插入正式读数；
        任一核验失败即回滚，正式蒸发点零增。受控闸外的普通池区段（无
        闸牌台账）保持既有登记路径。
        """
        gate = self.tide_locks.resolve_gate(pool_code, tide_ledger_id)
        held = False
        if gate is not None:
            self.tide_locks.acquire_gate_for_evap(gate, actor)
            held = True
        try:
            sampled = self.store.now_iso()
            # 甲口径：BEGIN IMMEDIATE 下把身份/锁态核验与正式插入置于同一写事务，
            # 任一核验失败即回滚，正式蒸发点零增。
            with self.store.transaction(immediate=True) as conn:
                if gate is not None:
                    # 甲口径：锁态 + 身份鉴权与正式插入同一事务，未锁即败。
                    self.tide_locks.check_writer_and_lock_in_tx(conn, actor, gate)
                cur = conn.execute(
                    """
                    INSERT INTO sb_evap_reading(
                        pool_code, sampled_at, brix_value, surface_temp_c, humidity_pct,
                        refract_source, operator_name, tide_ledger_id, humidity_source
                    ) VALUES (?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        pool_code.strip().upper(),
                        sampled,
                        brix_value,
                        surface_temp_c,
                        humidity_pct,
                        refract_source,
                        actor.display_name,
                        tide_ledger_id,
                        humidity_source,
                    ),
                )
                rid = int(cur.lastrowid or 0)
            self.store.audit(audit_action, "evap_reading", rid, actor.username, audit_detail)
            return self.get_reading(rid) or {}
        except PolicyViolation as exc:
            # 未锁拒写同样入审计编年，供巡检/交接对读；事务已回滚、正式点零增。
            if gate is not None and exc.code == "TIDE_LOCK_OPEN":
                self.store.audit(
                    "evap_write_denied",
                    "evap_reading",
                    None,
                    actor.username,
                    {"pool_code": pool_code, "gate_key": gate["gate_key"], "reason": exc.code},
                )
            raise
        finally:
            if held and gate is not None:
                self.tide_locks.release_gate_for_evap(gate, actor)

    def sample_manual(
        self,
        actor: OperatorProfile,
        pool_code: str,
        brix_value: float,
        surface_temp_c: float,
        humidity_pct: Optional[float],
        tide_ledger_id: Optional[int],
    ) -> Dict[str, Any]:
        self.policy.evap_brix_range(brix_value)
        self.policy.link_tide_to_evap(tide_ledger_id, pool_code)
        return self._commit_formal_reading(
            actor=actor,
            pool_code=pool_code,
            brix_value=brix_value,
            surface_temp_c=surface_temp_c,
            humidity_pct=humidity_pct,
            refract_source="manual",
            tide_ledger_id=tide_ledger_id,
            humidity_source="manual",
            audit_action="evap_manual",
            audit_detail={"pool_code": pool_code, "brix": brix_value},
        )

    def sample_from_refract_live(
        self,
        actor: OperatorProfile,
        pool_code: str,
        surface_temp_c: float,
        tide_ledger_id: Optional[int],
        include_humidity: bool = False,
    ) -> Dict[str, Any]:
        stub = get_refract_stub()
        live = stub.read_live_brix(allow_cache=False)
        if not live.get("ok"):
            raise PolicyViolation("REFRACT_OFF", live.get("reason", "折光仪读数失败"))
        brix = float(live["brix"])
        humidity_pct = None
        humidity_source = "none"
        if include_humidity:
            hstub = get_humidity_stub()
            hres = hstub.read_surface_humidity(allow_stale=False)
            if not hres.get("ok"):
                raise PolicyViolation("HUMIDITY_OFF", hres.get("reason", "湿度仪读数失败"))
            humidity_pct = float(hres["humidity_pct"])
            humidity_source = "live"
        self.policy.evap_brix_range(brix)
        self.policy.link_tide_to_evap(tide_ledger_id, pool_code)
        return self._commit_formal_reading(
            actor=actor,
            pool_code=pool_code,
            brix_value=brix,
            surface_temp_c=surface_temp_c,
            humidity_pct=humidity_pct,
            refract_source="refract_live",
            tide_ledger_id=tide_ledger_id,
            humidity_source=humidity_source,
            audit_action="evap_refract_live",
            audit_detail={"pool_code": pool_code, "brix": brix, "humidity": humidity_pct},
        )

    def pools_without_seal(self) -> List[Dict[str, Any]]:
        return self.store.fetch_all(
            """
            SELECT e.*
            FROM sb_evap_reading e
            LEFT JOIN sb_brine_seal s ON s.evap_reading_id=e.id AND s.status='sealed'
            WHERE s.id IS NULL
            ORDER BY e.sampled_at DESC
            LIMIT 40
            """
        )