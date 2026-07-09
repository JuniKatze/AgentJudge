"""契约修正候选的「弃用」记忆(方案 §5.1)。

候选本身由 reback 引擎**实时**算(审计边 × 契约),无需持久化;只有人工 **reject** 的弃用
需要记住,免得同一候选每次刷新又冒出来。结构极简:`skill → 被弃用到的目标档`。
采纳(approve)走 skill_store 重定级后,候选自然不再出现,故不需在此记录采纳。
"""

import json
from pathlib import Path


class RevisionStore:
    def __init__(self, path: Path):
        self._path = path
        self._dismissed: dict[str, str] = {}

    def load(self) -> None:
        try:
            if self._path.exists():
                self._dismissed = json.loads(self._path.read_text("utf-8")) or {}
        except Exception:
            self._dismissed = {}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._dismissed, ensure_ascii=False), encoding="utf-8")

    def dismiss(self, skill: str, to_band: str) -> None:
        self._dismissed[skill] = to_band
        self._save()

    def dismissed(self, skill: str) -> str | None:
        return self._dismissed.get(skill)

    def clear(self, skill: str) -> None:
        if skill in self._dismissed:
            del self._dismissed[skill]
            self._save()
