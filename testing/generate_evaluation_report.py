"""Run the offline evaluation dataset and write JSON and Markdown reports."""

from __future__ import annotations

import json
from pathlib import Path

from evaluation_harness import evaluate_dataset


ROOT = Path(__file__).parent
REPORT_DIR = ROOT / "reports"


def main() -> None:
    report = evaluate_dataset()
    REPORT_DIR.mkdir(exist_ok=True)
    (REPORT_DIR / "evaluation-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    lines = [
        "# Travel agent evaluation report",
        "",
        f"- Total cases: {report['total']}",
        f"- Passed: {report['passed']}",
        f"- Failed: {report['failed']}",
        f"- Pass rate: {report['pass_rate']:.1%}",
        "",
        "## Results by metric",
        "",
        "| Metric | Passed | Total | Pass rate |",
        "|---|---:|---:|---:|",
    ]
    for metric, summary in report["by_metric"].items():
        lines.append(f"| {metric} | {summary['passed']} | {summary['total']} | {summary['passed'] / summary['total']:.1%} |")
    lines.extend(["", "## Case details", ""])
    for case in report["cases"]:
        status = "PASS" if case["passed"] else "FAIL"
        lines.append(f"### {status} — `{case['id']}`")
        if case["failures"]:
            lines.extend(f"- {failure}" for failure in case["failures"])
        else:
            lines.append("- All assertions passed.")
        lines.append("")
    (REPORT_DIR / "evaluation-report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {REPORT_DIR / 'evaluation-report.json'}")
    print(f"Wrote {REPORT_DIR / 'evaluation-report.md'}")
    print(f"{report['passed']}/{report['total']} cases passed")


if __name__ == "__main__":
    main()
