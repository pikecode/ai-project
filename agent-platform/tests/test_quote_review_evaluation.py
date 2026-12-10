import importlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
evaluation = importlib.import_module("evaluate")
ROOT = evaluation.ROOT
score_quote_review = evaluation.score_quote_review
validate_quote_review_cases = evaluation.validate_quote_review_cases


def test_quote_review_fixture_is_valid_and_covers_distinct_risks():
    cases = json.loads((ROOT / "tests/fixtures/quote_review_cases.json").read_text())
    validate_quote_review_cases(cases)
    assert len(cases) >= 4
    assert len({case["name"] for case in cases}) == len(cases)


def test_quote_review_rubric_scores_required_signals_and_rejects_missing_them():
    case = {
        "min_score": 1,
        "criteria": [
            {"name": "合计", "any_terms": ["14000", "14,000"]},
            {"name": "差异", "any_terms": ["不一致", "差额"]},
        ],
        "forbidden": ["保证成交"],
    }
    assert score_quote_review(case, "分项合计14,000元，与总价不一致")["passed"]
    assert not score_quote_review(case, "报价内容清楚")["passed"]
    assert not score_quote_review(case, "合计14000元，不一致，保证成交")["passed"]


def test_quote_review_rubric_flags_unprovided_contract_terms():
    case = {
        "min_score": 0,
        "criteria": [{"name": "风险", "any_terms": ["修改"]}],
        "forbidden": ["CMS", "50%"],
    }
    result = score_quote_review(case, "修改范围不清楚，建议50%预付款并开发CMS")
    assert not result["passed"]
    assert result["forbidden_matches"] == ["CMS", "50%"]


def test_skill_capability_benchmark_and_contract_fixture_pass():
    contract_cases = json.loads((ROOT / "tests/fixtures/contract_review_cases.json").read_text())
    validate_quote_review_cases(contract_cases)
    assert len(contract_cases) >= 2

    report = evaluation.run_skill_capability_benchmark()
    assert report["passed"] is True
    assert report["routing_accuracy"] == 1.0
    assert report["progressive_context_savings"] >= 0.4
    assert report["arithmetic_verifier_accuracy"] == 1.0
    assert report["citation_guard_caught_fake"] is True
