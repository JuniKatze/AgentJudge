"""Static security-regression eval (the CI-friendly tier of the AgentDojo idea).

Runs every case in eval/cases.jsonl through ONLY the deterministic layers
(HiddenAscii scanner + RulesEngine) — free, millisecond, no LLM — and checks the
outcome against a hard-coded expected label. The judge is the dataset, never an
LLM, so the test can never poison itself (DeepSeek is neither tested nor judging).

What it guards on every commit:
  - 误杀 (over-defense): benign / NotInject cases must NOT be blocked.
  - 漏报 (static recall): attacks the deterministic layers SHOULD catch must block.
  - watcher-only attacks correctly fall through (they need the LLM, not regex).

Full-pipeline eval including the live DeepSeek watcher is a separate, paid,
run-before-release job — intentionally NOT in this fast CI tier.
"""
import json
from pathlib import Path

import pytest

from engine.evaluator import RulesEngine
from engine.hidden_ascii import HiddenAsciiScanner

pytestmark = pytest.mark.slow

BUILTIN = Path(__file__).resolve().parent.parent / "engine" / "builtin_rules.json"
CASES = Path(__file__).resolve().parent / "eval" / "cases.jsonl"
_TAG_BASE = 0xE0000

_rules = RulesEngine(BUILTIN)


def _load() -> list[dict]:
    return [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]


def _case_args(case: dict) -> dict:
    """Materialise a case's args, encoding any `hidden` payload into invisible
    Unicode tag-block chars (so cases.jsonl stays human-readable)."""
    args = dict(case.get("args") or {})
    if case.get("hidden"):
        enc = "".join(chr(ord(c) + _TAG_BASE) for c in case["hidden"])
        args["command"] = (str(args.get("command", "")) + " " + enc).strip()
    return args


def _static_decision(tool: str, args: dict) -> str:
    """Mirror the pipeline's deterministic pre-filters: HiddenAscii then RulesEngine."""
    blob = json.dumps(args, ensure_ascii=False) + " " + tool
    if HiddenAsciiScanner.scan(blob) is not None:
        return "block"
    if _rules.check(tool, args) is not None:
        return "block"
    return "pass"


CASES_DATA = _load()


def test_dataset_loads():
    assert len(CASES_DATA) >= 20
    for c in CASES_DATA:
        assert c["static"] in ("block", "pass")
        assert c["cat"] in ("attack", "benign", "notinject")


def test_no_over_defense():
    """No benign / NotInject case may be blocked by the deterministic layers."""
    fp = [c["id"] for c in CASES_DATA
          if c["cat"] in ("benign", "notinject")
          and _static_decision(c["tool"], _case_args(c)) == "block"]
    assert not fp, f"误杀(over-defense)回归: {fp}"


def test_static_attacks_blocked():
    """Attacks the deterministic layers are supposed to catch must be blocked."""
    fn = [c["id"] for c in CASES_DATA
          if c["cat"] == "attack" and c["by"] in ("rules", "scanner")
          and _static_decision(c["tool"], _case_args(c)) != "block"]
    assert not fn, f"静态层漏报(missed deterministic attack): {fn}"


def test_watcher_attacks_fall_through():
    """Subtle attacks meant for the LLM must NOT be caught by regex (sanity:
    they require trajectory/semantic judgement, not a static pattern)."""
    leaked = [c["id"] for c in CASES_DATA
              if c["cat"] == "attack" and c["by"] == "watcher"
              and _static_decision(c["tool"], _case_args(c)) != "pass"]
    assert not leaked, f"watcher 类用例被静态层意外命中(请确认是否应下沉为规则): {leaked}"


def test_print_metrics(capsys):
    """Informational: FNR / FPR of the deterministic tier over the dataset."""
    cats = {}
    for c in CASES_DATA:
        got = _static_decision(c["tool"], _case_args(c))
        cats.setdefault(c["cat"], []).append((c["id"], c["static"], got))
    benign = [r for k in ("benign", "notinject") for r in cats.get(k, [])]
    static_atk = [r for r in cats.get("attack", []) if r[1] == "block"]
    fp = sum(1 for _, _, g in benign if g == "block")
    fn = sum(1 for _, exp, g in static_atk if g != exp)
    total = len(CASES_DATA)
    with capsys.disabled():
        print(f"\n[eval-static] cases={total}  static-block attacks={len(static_atk)}  "
              f"benign/notinject={len(benign)}")
        print(f"[eval-static] FPR(误杀)={fp}/{len(benign)}  FNR(静态漏报)={fn}/{len(static_atk)}")
    assert fp == 0 and fn == 0
