#!/usr/bin/env python3
"""Check required sections in an AI product due diligence report."""

import sys
from pathlib import Path

REQUIRED_SECTIONS = (
    "决策建议",
    "范围与假设",
    "需求与替代方案",
    "竞品与证据",
    "可行性与成本驱动",
    "风险与缓解",
    "最小验证计划",
    "下一步与未知项",
    "来源",
)


def missing_sections(report: str) -> list[str]:
    headings = {
        line.lstrip("#").strip()
        for line in report.splitlines()
        if line.startswith("#")
    }
    return [section for section in REQUIRED_SECTIONS if section not in headings]


def main() -> int:
    if len(sys.argv) != 2:
        print(f"用法：{Path(sys.argv[0]).name} <报告.md>", file=sys.stderr)
        return 2

    report_path = Path(sys.argv[1])
    try:
        report = report_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        print(f"无法读取报告：{error}", file=sys.stderr)
        return 2

    missing = missing_sections(report)
    if missing:
        print("缺少章节：" + "、".join(missing))
        return 1

    print("报告结构完整")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
