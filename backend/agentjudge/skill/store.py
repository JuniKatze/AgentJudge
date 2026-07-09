"""AgentJudge 合约持久化存储 — 使用独立的 skills.db（与 audit.db 解耦）。

两张表：
- skill_info: 每个 skill 的基本信息，name UNIQUE，hash/risk/status/updated_at
- skill_contract: 每次 upsert 追加一条合约行，关联 skill_id
"""

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from .contract import SkillContract

# ── Schema ────────────────────────────────────────────────────────────────────
_SCHEMA = """
CREATE TABLE IF NOT EXISTS skill_info (
    skill_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT UNIQUE NOT NULL,
    version    TEXT,
    hash       TEXT,
    risk       TEXT,
    status     TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS skill_contract (
    contract_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id     INTEGER NOT NULL,
    can          TEXT,
    must         TEXT,
    cannot       TEXT,
    trifecta     TEXT,
    decl_vs_impl TEXT,
    intent_grade TEXT,
    findings     TEXT,
    detail       TEXT,
    created_at   TEXT,
    FOREIGN KEY (skill_id) REFERENCES skill_info(skill_id)
);
CREATE INDEX IF NOT EXISTS idx_contract_skill_id ON skill_contract(skill_id);
"""


class SkillStore:
    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    def init(self) -> None:
        """建表（不存在则创建）。"""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._migrate_detail_column()
            self._conn.commit()

    def _migrate_detail_column(self) -> None:
        """旧库（detail 列出现前建的）补列：CREATE IF NOT EXISTS 不会给已存在表加列。
        必须在持有 self._lock 时调用。"""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(skill_contract)")}
        if "detail" not in cols:
            self._conn.execute("ALTER TABLE skill_contract ADD COLUMN detail TEXT")

    def upsert(self, contract: SkillContract, findings: list[dict], risk: str) -> None:
        """插入或替换 skill_info，并追加一条新的 skill_contract 行。"""
        if self._conn is None:
            return
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            # 先 upsert skill_info，状态重置为 active
            self._conn.execute(
                """
                INSERT INTO skill_info (name, version, hash, risk, status, updated_at)
                VALUES (?, '', ?, ?, 'active', ?)
                ON CONFLICT(name) DO UPDATE SET
                    hash       = excluded.hash,
                    risk       = excluded.risk,
                    status     = 'active',
                    updated_at = excluded.updated_at
                """,
                (contract.skill, contract.package_hash, risk, now),
            )
            # 拿到 skill_id
            row = self._conn.execute(
                "SELECT skill_id FROM skill_info WHERE name = ?", (contract.skill,)
            ).fetchone()
            skill_id = row["skill_id"]

            # 追加一条合约行（detail 承载证据链/治理产物，summary 列保持原形状）
            detail = json.dumps({
                "capabilities": contract.capabilities,
                "taint": contract.taint,
                "recommendations": contract.recommendations,
                "dicv_items": contract.dicv_items,
                "injection_alert": contract.injection_alert,
                "risk_subscores": contract.risk_subscores,
                "decl_source": contract.decl_source,
                "trifecta_evidence": contract.trifecta_evidence,
            })
            self._conn.execute(
                """
                INSERT INTO skill_contract
                    (skill_id, can, must, cannot, trifecta, decl_vs_impl, intent_grade, findings, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    skill_id,
                    json.dumps(contract.can),
                    json.dumps(contract.must),
                    json.dumps(contract.cannot),
                    json.dumps(contract.trifecta),
                    contract.decl_vs_impl,
                    contract.intent_grade,
                    json.dumps(findings),
                    detail,
                    now,
                ),
            )
            self._conn.commit()

    def get(self, skill_name: str) -> dict | None:
        """按名称查询 skill，返回 {contract, findings, risk, status, hash} 或 None。"""
        if self._conn is None:
            return None
        # 在同一把锁内完成 skill_info + skill_contract 两次查询，消除 TOCTOU 窗口
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM skill_info WHERE name = ?", (skill_name,)
            ).fetchone()
            if row is None:
                return None
            return self._assemble_locked(dict(row))

    def get_by_hash(self, package_hash: str) -> dict | None:
        """按 package_hash 查询 skill，返回最近一条或 None。"""
        if self._conn is None:
            return None
        # 在同一把锁内完成 skill_info + skill_contract 两次查询，消除 TOCTOU 窗口
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM skill_info WHERE hash = ? ORDER BY skill_id DESC LIMIT 1",
                (package_hash,),
            ).fetchone()
            if row is None:
                return None
            return self._assemble_locked(dict(row))

    def list(self) -> list[dict]:
        """返回所有 skill 的摘要列表（newest first），每项 {name, risk, status, hash}。"""
        if self._conn is None:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, risk, status, hash FROM skill_info ORDER BY skill_id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # ── 内部辅助 ──────────────────────────────────────────────────────────────

    def _assemble_locked(self, info_row: dict) -> dict:
        """将 skill_info 行与最新 skill_contract 行拼装为完整 dict。

        必须在调用方持有 self._lock 时调用，不再重复加锁。
        若 _conn 已关闭则返回 None。
        """
        if self._conn is None:
            return None
        skill_id = info_row["skill_id"]
        c_row = self._conn.execute(
                "SELECT * FROM skill_contract WHERE skill_id = ? ORDER BY contract_id DESC LIMIT 1",
                (skill_id,),
            ).fetchone()

        contract_dict: dict = {}
        findings: list = []
        if c_row:
            c = dict(c_row)
            contract_dict = {
                "skill": info_row["name"],
                "package_hash": info_row["hash"],
                "can": json.loads(c["can"] or "{}"),
                "must": json.loads(c["must"] or "[]"),
                "cannot": json.loads(c["cannot"] or "[]"),
                "trifecta": json.loads(c["trifecta"] or "{}"),
                "decl_vs_impl": c["decl_vs_impl"],
                "intent_grade": c["intent_grade"],
            }
            # detail（证据链/治理产物）展开回 contract_dict；旧行无 detail 列或为空则给默认。
            detail = json.loads(c["detail"] or "{}") if "detail" in c else {}
            contract_dict["capabilities"] = detail.get("capabilities") or []
            contract_dict["taint"] = detail.get("taint") or []
            contract_dict["recommendations"] = detail.get("recommendations") or []
            contract_dict["dicv_items"] = detail.get("dicv_items") or []
            contract_dict["injection_alert"] = bool(detail.get("injection_alert"))
            contract_dict["risk_subscores"] = detail.get("risk_subscores") or {}
            contract_dict["decl_source"] = detail.get("decl_source") or "regex"
            contract_dict["trifecta_evidence"] = detail.get("trifecta_evidence") or {}
            findings = json.loads(c["findings"] or "[]")

        return {
            "contract": contract_dict,
            "findings": findings,
            "risk": info_row["risk"],
            "status": info_row["status"],
            "hash": info_row["hash"],
        }
