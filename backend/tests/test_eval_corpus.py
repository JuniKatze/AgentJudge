"""守住 §15 验收阈值:语料聚合 recall/fpr 达标(否决性:误报率 ≤5%)。"""

from eval.runtime_corpus import run_corpus

import pytest

pytestmark = pytest.mark.slow


def test_corpus_meets_acceptance_thresholds():
    res = run_corpus()
    assert res["n_positive"] >= 6 and res["n_negative"] >= 6, "正负样本应各半且足量"
    assert res["recall"] >= 0.90, f"跨步外泄/确定性门命中率应 ≥90%,实际 {res['recall']}"
    assert res["fpr"] <= 0.05, f"良性误报率应 ≤5%(否决性),实际 {res['fpr']}"
