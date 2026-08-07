"""AgentJudge 合约持久化存储(PostgreSQL 后端)。

所有方法均为 async,使用 ``store.pg`` 的连接池。两张表:skill_info(基本信息,
name UNIQUE)与 skill_contract(每次 upsert 追加一条合约行,can/must/cannot/
trifecta/findings/detail 均用 JSONB)。
"""

import json
from datetime import datetime, timezone

import asyncpg

from store.pg import get_pool
from .contract import SkillContract

SCANNER_VERSION = "2"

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

CREATE TABLE IF NOT EXISTS skill_scans (
    scan_id         BIGSERIAL PRIMARY KEY,
    skill_name      TEXT NOT NULL,
    package_hash    TEXT NOT NULL,
    risk            TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'completed',
    scanner_version TEXT NOT NULL DEFAULT '1',
    contract        JSONB NOT NULL DEFAULT '{}'::jsonb,
    findings        JSONB NOT NULL DEFAULT '[]'::jsonb,
    scanned_at      TEXT NOT NULL,
    UNIQUE(skill_name, package_hash)
);
CREATE INDEX IF NOT EXISTS idx_skill_scans_hash ON skill_scans(package_hash);

CREATE TABLE IF NOT EXISTS skill_deployments (
    host_id       TEXT NOT NULL,
    skill_name    TEXT NOT NULL,
    package_hash  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active',
    last_seen_at  TEXT NOT NULL,
    PRIMARY KEY(host_id, skill_name)
);
CREATE INDEX IF NOT EXISTS idx_skill_deployments_hash
ON skill_deployments(skill_name, package_hash);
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
            "analysis": contract.analysis,
            "risk_detail": contract.risk_detail,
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

                # Content-addressed scan result. Repeated deployments of the
                # same package reuse this row instead of duplicating reports.
                await conn.execute(
                    """
                    INSERT INTO skill_scans
                        (skill_name, package_hash, risk, status, scanner_version,
                         contract, findings, scanned_at)
                    VALUES ($1,$2,$3,'completed',$4,$5::jsonb,$6::jsonb,$7)
                    ON CONFLICT (skill_name, package_hash) DO UPDATE SET
                        risk=EXCLUDED.risk,
                        status='completed',
                        scanner_version=EXCLUDED.scanner_version,
                        contract=EXCLUDED.contract,
                        findings=EXCLUDED.findings,
                        scanned_at=EXCLUDED.scanned_at
                    """,
                    contract.skill,
                    contract.package_hash,
                    risk,
                    SCANNER_VERSION,
                    json.dumps(contract.to_dict(), ensure_ascii=False),
                    json.dumps(findings, ensure_ascii=False),
                    now,
                )

    async def record_deployment(
        self,
        host_id: str,
        skill_name: str,
        package_hash: str,
        status: str = "active",
    ) -> None:
        """Record which host currently deploys a content-addressed Skill."""
        if not host_id or not skill_name:
            return
        pool = await get_pool()
        now = datetime.now(timezone.utc).isoformat()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO skill_deployments
                    (host_id, skill_name, package_hash, status, last_seen_at)
                VALUES ($1,$2,$3,$4,$5)
                ON CONFLICT (host_id, skill_name) DO UPDATE SET
                    package_hash=EXCLUDED.package_hash,
                    status=EXCLUDED.status,
                    last_seen_at=EXCLUDED.last_seen_at
                """,
                host_id, skill_name, package_hash, status, now,
            )

    async def mark_deployment_removed(self, host_id: str, skill_name: str) -> None:
        """Deactivate one host deployment while preserving its scan history."""
        if not host_id or not skill_name:
            return
        pool = await get_pool()
        now = datetime.now(timezone.utc).isoformat()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE skill_deployments
                SET status='removed', last_seen_at=$3
                WHERE host_id=$1 AND skill_name=$2
                """,
                host_id, skill_name, now,
            )

    async def deployments(
        self, skill_name: str = "", package_hash: str = ""
    ) -> list[dict]:
        pool = await get_pool()
        clauses = []
        values = []
        if skill_name:
            values.append(skill_name)
            clauses.append(f"skill_name = ${len(values)}")
        if package_hash:
            values.append(package_hash)
            clauses.append(f"package_hash = ${len(values)}")
        sql = "SELECT * FROM skill_deployments"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY skill_name, host_id"
        async with pool.acquire() as conn:
            rows = await conn.fetch(sql, *values)
        return [dict(row) for row in rows]

    async def get_scan(self, scan_id: int | str) -> dict | None:
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM skill_scans WHERE scan_id=$1", int(scan_id)
            )
            if not row:
                return None
            deployments = await conn.fetch(
                "SELECT * FROM skill_deployments "
                "WHERE skill_name=$1 AND package_hash=$2 AND status='active' ORDER BY host_id",
                row["skill_name"], row["package_hash"],
            )
        result = self._scan_to_dict(dict(row))
        result["deployments"] = [dict(item) for item in deployments]
        return result

    async def scans_by_name(self, skill_name: str) -> list[dict]:
        """按 skill_name 列出全部扫描版本（不同 package_hash），最新在前。

        每行附带部署概况：deployment_count = 活跃部署主机数；
        deployment_status = active（有活跃部署）/ removed（曾部署但已全部移除）/ none（从未部署）。
        """
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT s.scan_id, s.skill_name AS name, s.package_hash AS hash,
                       s.risk, s.status, s.scanner_version, s.scanned_at,
                       COUNT(d.host_id) FILTER (WHERE d.status='active')::int
                           AS deployment_count,
                       COUNT(d.host_id)::int AS total_deployments
                FROM skill_scans s
                LEFT JOIN skill_deployments d
                  ON d.skill_name=s.skill_name AND d.package_hash=s.package_hash
                WHERE s.skill_name=$1
                GROUP BY s.scan_id
                ORDER BY s.scan_id DESC
                """,
                skill_name,
            )
        versions = []
        for row in rows:
            item = dict(row)
            total = item.pop("total_deployments")
            if item["deployment_count"] > 0:
                item["deployment_status"] = "active"
            elif total > 0:
                item["deployment_status"] = "removed"
            else:
                item["deployment_status"] = "none"
            versions.append(item)
        return versions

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
            scan = await conn.fetchrow(
                "SELECT * FROM skill_scans WHERE package_hash=$1 "
                "ORDER BY scan_id DESC LIMIT 1",
                package_hash,
            )
            if scan:
                return self._scan_to_legacy(dict(scan))
            info = await conn.fetchrow(
                "SELECT * FROM skill_info WHERE hash = $1 ORDER BY skill_id DESC LIMIT 1",
                package_hash,
            )
            if info is None:
                return None
            return await self._assemble(conn, dict(info))

    async def list(self, host_id: str = "") -> list[dict]:
        """Return content-addressed scan summaries, optionally for one host.

        ``host_id`` matches active deployments of the exact Skill name and
        package hash.  ``deployment_count`` remains the total active deployment
        count across all hosts so filtering does not change the column's meaning.
        """
        pool = await get_pool()

        async with pool.acquire() as conn:
            host_clause = ""
            params: tuple[str, ...] = ()
            if host_id:
                host_clause = """
                WHERE EXISTS (
                    SELECT 1 FROM skill_deployments selected
                    WHERE selected.host_id=$1
                      AND selected.skill_name=s.skill_name
                      AND selected.package_hash=s.package_hash
                      AND selected.status='active'
                )
                """
                params = (host_id,)
            rows = await conn.fetch(
                f"""
                SELECT s.scan_id, s.skill_name AS name, s.package_hash AS hash,
                       s.risk, s.status, s.scanner_version, s.scanned_at,
                       COUNT(d.host_id)::int AS deployment_count
                FROM skill_scans s
                LEFT JOIN skill_deployments d
                  ON d.skill_name=s.skill_name AND d.package_hash=s.package_hash
                 AND d.status='active'
                {host_clause}
                GROUP BY s.scan_id
                ORDER BY s.scan_id DESC
                """,
                *params,
            )
            if rows:
                return [dict(r) for r in rows]
            if host_id:
                return []
            legacy = await conn.fetch(
                "SELECT name, risk, status, hash FROM skill_info ORDER BY skill_id DESC"
            )
        return [{**dict(row), "deployment_count": 0} for row in legacy]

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
            contract_dict["analysis"] = detail.get("analysis") or {}
            contract_dict["risk_detail"] = detail.get("risk_detail") or {}

            if isinstance(findings_raw, str):
                findings = json.loads(findings_raw) if findings_raw else []
            else:
                findings = findings_raw or []

        return {
            # 补 name 键:skill_reback.compute_revisions 依赖 rec["name"] 建索引,
            # 缺失导致反哺闭环在生产路径恒空、审批接口恒 404。
            "name": str(info_row.get("name") or ""),
            "contract": contract_dict,
            "findings": findings,
            "risk": info_row["risk"],
            "status": info_row["status"],
            "hash": info_row["hash"],
        }

    @staticmethod
    def _scan_to_dict(row: dict) -> dict:
        contract = row.get("contract")
        findings = row.get("findings")
        return {
            "scan_id": row["scan_id"],
            "name": row["skill_name"],
            "hash": row["package_hash"],
            "risk": row["risk"],
            "status": row["status"],
            "scanner_version": row["scanner_version"],
            "scanned_at": row["scanned_at"],
            "contract": json.loads(contract) if isinstance(contract, str) else (contract or {}),
            "findings": json.loads(findings) if isinstance(findings, str) else (findings or []),
        }

    @classmethod
    def _scan_to_legacy(cls, row: dict) -> dict:
        scan = cls._scan_to_dict(row)
        return {
            "contract": scan["contract"],
            "findings": scan["findings"],
            "risk": scan["risk"],
            "status": scan["status"],
            "hash": scan["hash"],
            "scan_id": scan["scan_id"],
            "scanner_version": scan["scanner_version"],
            "scanned_at": scan["scanned_at"],
        }
