"""声明式 Agent 确定性核验器（零额外模型成本，防止算术/结构/引用幻觉）。"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

AMOUNT_TOKEN_RE = re.compile(
    r"(?P<prefix>[^\n，。；、,.;：:]{0,18}?)"
    r"(?P<value>\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
    r"\s*(?P<unit>万元|万|元|块|RMB|CNY)"
)
TOTAL_KEYWORDS = ("总计", "合计", "总价", "共计", "总费用", "总金额", "报价总额", "报价单总价")
BUDGET_KEYWORDS = ("预算",)
NON_ITEM_KEYWORDS = ("预付", "定金", "首付", "尾款", "单价", "每小时", "每天", "每月", "人均")
MISMATCH_TERMS = ("不一致", "不相符", "有差异", "差额", "超出", "多出", "少于", "对不上")
CITATION_RE = re.compile(r"\bKB-[a-f0-9]{16}\b")
URL_RE = re.compile(r"https?://[^\s<>\"'\)\]\u3000-\u303f\uff00-\uffef]+")


def _parse_amount(raw_value: str, unit: str) -> Decimal | None:
    try:
        amount = Decimal(raw_value.replace(",", ""))
    except InvalidOperation:
        return None
    if unit in {"万", "万元"}:
        amount *= Decimal("10000")
    return amount


def _format_amount(value: Decimal) -> str:
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def analyze_quote_arithmetic(text: str) -> dict:
    """确定性提取报价分项金额与标称总价，核对加总是否一致。"""
    line_items: list[dict] = []
    stated_totals: list[Decimal] = []
    budgets: list[Decimal] = []

    for match in AMOUNT_TOKEN_RE.finditer(text or ""):
        prefix = match.group("prefix").strip()
        amount = _parse_amount(match.group("value"), match.group("unit"))
        if amount is None:
            continue
        if any(keyword in prefix for keyword in TOTAL_KEYWORDS):
            stated_totals.append(amount)
            continue
        if any(keyword in prefix for keyword in BUDGET_KEYWORDS):
            budgets.append(amount)
            continue
        if any(keyword in prefix for keyword in NON_ITEM_KEYWORDS):
            continue
        line_items.append({"label": prefix or "分项", "amount": amount})

    if not line_items and not stated_totals:
        return {
            "verifier": "quote_arithmetic",
            "status": "no_amounts",
            "mismatch": False,
            "note": "【系统算术核验】原文未检测到明确分项金额或总价，请提醒先补充需求与金额后再报价，切勿猜测价格。",
        }

    if len(line_items) < 2:
        return {
            "verifier": "quote_arithmetic",
            "status": "insufficient_breakdown",
            "mismatch": False,
            "line_items": [
                {"label": item["label"], "amount": _format_amount(item["amount"])}
                for item in line_items
            ],
            "stated_total": _format_amount(stated_totals[-1]) if stated_totals else None,
            "note": "【系统算术核验】原文未提供多项分项报价明细，无法做分项加总验算；请提醒发送前人工复核金额。",
        }

    computed_sum = sum((item["amount"] for item in line_items), Decimal("0"))
    sum_str = _format_amount(computed_sum)
    expr = " + ".join(_format_amount(item["amount"]) for item in line_items)
    target_total = stated_totals[-1] if stated_totals else (budgets[-1] if budgets else None)
    target_label = "标称总价" if stated_totals else "客户预算"

    if target_total is None:
        return {
            "verifier": "quote_arithmetic",
            "status": "sum_only",
            "mismatch": False,
            "computed_sum": sum_str,
            "line_items": [
                {"label": item["label"], "amount": _format_amount(item["amount"])}
                for item in line_items
            ],
            "note": (
                f"【系统算术核验】检测到 {len(line_items)} 项分项金额相加为 {sum_str} 元（{expr}），"
                "但原文未写明总价；请提醒补充明确总价并人工核对。"
            ),
        }

    total_str = _format_amount(target_total)
    diff = computed_sum - target_total
    if diff != 0:
        diff_str = _format_amount(abs(diff))
        return {
            "verifier": "quote_arithmetic",
            "status": "mismatch",
            "mismatch": True,
            "computed_sum": sum_str,
            "stated_total": total_str,
            "difference": diff_str,
            "line_items": [
                {"label": item["label"], "amount": _format_amount(item["amount"])}
                for item in line_items
            ],
            "note": (
                f"【系统算术核验】高优先级异常：分项金额相加为 {sum_str} 元（{expr}），"
                f"与{target_label} {total_str} 元不一致，差额 {diff_str} 元。"
                "审阅结论中必须明确写出分项合计金额、指出不一致，并提醒发送前人工核对总价。"
            ),
        }

    return {
        "verifier": "quote_arithmetic",
        "status": "matched",
        "mismatch": False,
        "computed_sum": sum_str,
        "stated_total": total_str,
        "line_items": [
            {"label": item["label"], "amount": _format_amount(item["amount"])}
            for item in line_items
        ],
        "note": (
            f"【系统算术核验】分项金额相加为 {sum_str} 元（{expr}），"
            f"与{target_label} {total_str} 元一致；仍需提醒发送前人工核对总价。"
        ),
    }


def run_pre_verifiers(names: tuple[str, ...], user_text: str) -> dict[str, dict]:
    """运行最终生成前的确定性核验器，返回可注入提示词的结构化结果。"""
    results: dict[str, dict] = {}
    for name in names:
        if name == "quote_arithmetic":
            results[name] = analyze_quote_arithmetic(user_text)
    return results


def _format_with_commas(raw: str) -> str:
    if "." in raw:
        whole, frac = raw.split(".", 1)
        return f"{int(whole):,}.{frac}"
    return f"{int(raw):,}"


def _normalize_url(url: str) -> str:
    return (url or "").strip().rstrip(".,;:!?/）)】》")


def _extract_allowed_urls(tool_results: list[dict]) -> set[str]:
    allowed: set[str] = set()
    for record in tool_results or []:
        if not isinstance(record, dict) or not record.get("success"):
            continue
        result = record.get("result")
        if not isinstance(result, dict):
            continue
        if result.get("url"):
            norm = _normalize_url(str(result["url"]))
            if norm:
                allowed.add(norm)
        for item in result.get("results", []):
            if isinstance(item, dict) and item.get("url"):
                norm = _normalize_url(str(item["url"]))
                if norm:
                    allowed.add(norm)
    return allowed


def _extract_allowed_citations(tool_results: list[dict]) -> set[str]:
    allowed: set[str] = set()
    for record in tool_results or []:
        if not isinstance(record, dict):
            continue
        result = record.get("result")
        if isinstance(result, dict):
            for hit in result.get("results", []):
                if isinstance(hit, dict) and hit.get("source_id"):
                    allowed.add(str(hit["source_id"]))
    return allowed


def run_post_verifiers(
    names: tuple[str, ...],
    *,
    answer: str,
    pre_results: dict[str, dict] | None = None,
    required_sections: tuple[str, ...] = (),
    tool_results: list[dict] | None = None,
) -> dict:
    """运行最终输出后的确定性核验器，返回总结果与待修复缺陷列表。"""
    checks: list[dict] = []
    issues: list[str] = []
    pre_results = pre_results or {}
    text = answer or ""

    for name in names:
        if name == "required_sections":
            missing = [section for section in required_sections if section not in text]
            passed = not missing
            checks.append(
                {
                    "name": "required_sections",
                    "passed": passed,
                    "detail": (
                        "全部必填章节齐全" if passed else f"缺少必填章节：{', '.join(missing)}"
                    ),
                }
            )
            if not passed:
                issues.append(f"回答缺少以下必填章节或关键词：{', '.join(missing)}。")

        elif name == "quote_arithmetic_reported":
            arith = pre_results.get("quote_arithmetic") or {}
            if not arith.get("mismatch"):
                checks.append(
                    {
                        "name": "quote_arithmetic_reported",
                        "passed": True,
                        "detail": "未触发算术异常或无需额外纠偏",
                    }
                )
            else:
                computed = str(arith.get("computed_sum", ""))
                comma_computed = _format_with_commas(computed) if computed else ""
                has_sum = bool(computed) and (computed in text or comma_computed in text)
                has_mismatch = any(term in text for term in MISMATCH_TERMS)
                passed = has_sum and has_mismatch
                detail = (
                    f"已明确指出分项合计 {computed} 元与总价不一致"
                    if passed
                    else f"未完整指出分项合计 {computed} 元与总价 {arith.get('stated_total')} 元不一致"
                )
                checks.append(
                    {
                        "name": "quote_arithmetic_reported",
                        "passed": passed,
                        "detail": detail,
                    }
                )
                if not passed:
                    issues.append(
                        f"原文分项相加为 {computed} 元，与标称总价 {arith.get('stated_total')} 元不一致"
                        f"（差额 {arith.get('difference')} 元），回答必须明确写出 {computed} 并指出合计不一致。"
                    )

        elif name == "citation_integrity":
            cited = set(CITATION_RE.findall(text))
            allowed = _extract_allowed_citations(tool_results or [])
            unknown = sorted(cited - allowed) if cited else []
            passed = not unknown
            checks.append(
                {
                    "name": "citation_integrity",
                    "passed": passed,
                    "detail": (
                        "引用溯源核验通过"
                        if passed
                        else f"包含未检索到的引用：{', '.join(unknown)}"
                    ),
                }
            )
            if not passed:
                issues.append(f"回答引用了未检索到的来源编号：{', '.join(unknown)}，请删除或替换。")

        elif name == "url_citation_integrity":
            allowed_urls = _extract_allowed_urls(tool_results or [])
            cited_urls = {_normalize_url(m) for m in URL_RE.findall(text) if _normalize_url(m)}
            fabricated = sorted(cited_urls - allowed_urls) if cited_urls else []
            if fabricated:
                checks.append(
                    {
                        "name": "url_citation_integrity",
                        "passed": False,
                        "detail": f"包含未检索到的网页链接：{', '.join(fabricated[:3])}",
                    }
                )
                allowed_hint = (
                    f"；本次真实检索到的可用链接仅有：{', '.join(sorted(allowed_urls)[:6])}"
                    if allowed_urls
                    else "；本次未检索到任何网页链接，请勿输出 URL"
                )
                issues.append(
                    f"回答包含未在联网工具结果中出现的链接：{', '.join(fabricated[:3])}，"
                    f"请删除这些编造链接{allowed_hint}。"
                )
            elif allowed_urls and not cited_urls:
                checks.append(
                    {
                        "name": "url_citation_integrity",
                        "passed": False,
                        "detail": "已获取网页证据但报告未附带任何真实来源链接",
                    }
                )
                sample_urls = ", ".join(sorted(allowed_urls)[:3])
                issues.append(
                    f"报告未引用已检索到的网页来源链接，请在关键结论或来源清单中附上真实 URL（如 {sample_urls}）。"
                )
            else:
                checks.append(
                    {
                        "name": "url_citation_integrity",
                        "passed": True,
                        "detail": (
                            f"已核验 {len(cited_urls)} 条真实网页来源链接"
                            if cited_urls
                            else "无网页链接引用（未触发虚假链接）"
                        ),
                    }
                )

    return {
        "passed": not issues,
        "checks": checks,
        "issues": issues,
    }
