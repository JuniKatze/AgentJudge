"""AgentJudge 合约持久化存储（PostgreSQL 后端）。

与 skill/store.py（SQLite）接口一致，但所有方法均为 async，使用 agentjudge.store.pg 连接池。

两张表：
- skill_info: 每个 skill 的基本信息，name UNIQUE，hash/risk/status/updated_at
- skill_contract: 每次 upsert 追加一条合约行，关联 skill_id，can/must/cannot/trifecta/findings/detail 均用 JSONB
"""

import json
from datetime import datetime, timezone

import asyncpg

from agentjudge.store.pg import get_pool
from .contract import SkillContract

# ── DDL ─────────────────────────────────────────────────────────────────────────
_DDL = """
CREATE TABLE IF NOT EXISTS skill_info (
    skill_id   SERIAL PRIMARY KEY,
    name       TEXT UNIQUE NOT NULL,
    version    TEXT,
    hash       TEXT,
    risk       TEXT,
    status     TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS skill_contract (
    contract_id  SERIAL PRIMARY KEY,
    skill_id     INTEGER NOT NULL,
    can          JSONB,
    must         JSONB,
    cannot       JSONB,
    trifecta     JSONB,
    decl_vs_impl TEXT,
    intent_grade TEXT,
    findings     JSONB,
    detail       JSONB,
    created_at   TEXT,
    FOREIGN KEY (skill_id) REFERENCES skill_info(skill_id)
);

CREATE INDEX IF NOT EXISTS idx_contract_skill_id ON skill_contract(skill_id);
"""


class SkillStore:
    """PostgreSQL 版 SkillStore。所有方法均为 async，通过 get_pool() 获取连接。"""

    def __init__(self) -> None:
        self._ready = False

    async def init(self) -> None:
        """建表（不存在则创建）。"""
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(_DDL)
        self._ready = True

    async def close(self) -> None:
        """No-op for PG — the pool is managed externally via ``close_pool()``."""
        pass

    async def upsert(self, contract: SkillContract, findings: list[dict], risk: str) -> None:
        """插入或替换 skill_info，并追加一条新的 skill_contract 行。"""
        pool = await get_pool()
        now = datetime.now(timezone.utc).isoformat()

        detail = {
            "capabilities": contract.capabilities,
            "taint": contract.taint,
            "recommendations": contract.recommendations,
            "dicv_items": contract.dicv_items,
            "injection_alert": contract.injection_alert,
            "risk_subscores": contract.risk_subscores,
            "decl_source": contract.decl_source,
            "trifecta_evidence": contract.trifecta_evidence,
        }

        async with pool.acquire() as conn:
            async with conn.transaction():
                # upsert skill_info，状态重置为 active
                row = await conn.fetchrow(
                    """
                    INSERT INTO skill_info (name, version, hash, risk, status, updated_at)
                    VALUES ($1, '', $2, $3, 'active', $4)
                    ON CONFLICT (name) DO UPDATE SET
                        hash       = EXCLUDED.hash,
                        risk       = EXCLUDED.risk,
                        status     = 'active',
                        updated_at = EXCLUDED.updated_at
                    RETURNING skill_id
                    """,
                    contract.skill,
                    contract.package_hash,
                    risk,
                    now,
                )
                skill_id = row["skill_id"]

                # 追加一条合约行
                await conn.execute(
                    """
                    INSERT INTO skill_contract
                        (skill_id, can, must, cannot, trifecta, decl_vs_impl, intent_grade, findings, detail, created_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                    """,
                    skill_id,
                    json.dumps(contract.can),
                    json.dumps(contract.must),
                    json.dumps(contract.cannot),
                    json.dumps(contract.trifecta),
                    contract.decl_vs_impl,
                    contract.intent_grade,
                    json.dumps(findings),
                    json.dumps(detail),
                    now,
                )

    async def get(self, skill_name: str) -> dict | None:
        """按名称查询 skill，返回 {contract, findings, risk, status, hash} 或 None。"""
        pool = await get_pool()

        async with pool.acquire() as conn:
            info = await conn.fetchrow(
                "SELECT * FROM skill_info WHERE name = $1", skill_name
            )
            if info is None:
                return None
            return await self._assemble(conn, dict(info))

    async def get_by_hash(self, package_hash: str) -> dict | None:
        """按 package_hash 查询 skill，返回最近一条或 None。"""
        pool = await get_pool()

        async with pool.acquire() as conn:
            info = await conn.fetchrow(
                "SELECT * FROM skill_info WHERE hash = $1 ORDER BY skill_id DESC LIMIT 1",
                package_hash,
            )
            if info is None:
                return None
            return await self._assemble(conn, dict(info))

    async def list(self) -> list[dict]:
        """返回所有 skill 的摘要列表（newest first），每项 {name, risk, status, hash}。"""
        pool = await get_pool()

        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT name, risk, status, hash FROM skill_info ORDER BY skill_id DESC"
            )
        return [dict(r) for r in rows]

    # ── 内部辅助 ──────────────────────────────────────────────────────────────────

    async def _assemble(self, conn: asyncpg.Connection, info_row: dict) -> dict:
        """将 skill_info 行与最新 skill_contract 行拼装为完整 dict。

        调用方传入已持有的连接，不再重复获取。
        """
        skill_id = info_row["skill_id"]
        c_row = await conn.fetchrow(
            "SELECT * FROM skill_contract WHERE skill_id = $1 ORDER BY contract_id DESC LIMIT 1",
            skill_id,
        )

        contract_dict: dict = {}
        findings: list = []
        if c_row:
            c = dict(c_row)
            can = c["can"]
            must = c["must"]
            cannot = c["cannot"]
            trifecta = c["trifecta"]
            detail_raw = c["detail"]
            findings_raw = c["findings"]

            contract_dict = {
                "skill": info_row["name"],
                "package_hash": info_row["hash"],
                "can": json.loads(can) if isinstance(can, str) else (can or {}),
                "must": json.loads(must) if isinstance(must, str) else (must or []),
                "cannot": json.loads(cannot) if isinstance(cannot, str) else (cannot or []),
                "trifecta": json.loads(trifecta) if isinstance(trifecta, str) else (trifecta or {}),
                "decl_vs_impl": c["decl_vs_impl"],
                "intent_grade": c["intent_grade"],
            }

            # detail（证据链/治理产物）展开回 contract_dict
            if isinstance(detail_raw, str):
                detail = json.loads(detail_raw) if detail_raw else {}
            else:
                detail = detail_raw or {}
            contract_dict["capabilities"] = detail.get("capabilities") or []
            contract_dict["taint"] = detail.get("taint") or []
            contract_dict["recommendations"] = detail.get("recommendations") or []
            contract_dict["dicv_items"] = detail.get("dicv_items") or []
            contract_dict["injection_alert"] = bool(detail.get("injection_alert"))
            contract_dict["risk_subscores"] = detail.get("risk_subscores") or {}
            contract_dict["decl_source"] = detail.get("decl_source") or "regex"
            contract_dict["trifecta_evidence"] = detail.get("trifecta_evidence") or {}

            if isinstance(findings_raw, str):
                findings = json.loads(findings_raw) if findings_raw else []
            else:
                findings = findings_raw or []

        return {
            "contract": contract_dict,
            "findings": findings,
            "risk": info_row["risk"],
            "status": info_row["status"],
            "hash": info_row["hash"],
        }
