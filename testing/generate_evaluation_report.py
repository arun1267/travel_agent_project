"""Run travel evaluations and write model-specific JSON and Markdown reports."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from evaluation_harness import DATASET_PATH, PROJECT_ROOT, evaluate_dataset


REPORT_DIR = Path(__file__).with_name("reports")


def markdown(report: dict) -> str:
    lines = [
        "# Travel agent evaluation report",
        "",
        f"- Mode: {report['mode']}",
        f"- Run started (UTC): {report['started_at']}",
        f"- Travel data: {report['tool_data']}",
    ]
    if report["mode"] == "live":
        lines.extend([
            f"- Bedrock model: {report['model_id']}",
            f"- AWS region: {report['region']}",
            f"- Bedrock responses: {report['model_responses']} from {report['model_attempts']} attempts",
        ])
        if report["usage"]:
            lines.append(
                f"- Model tokens reported: {report['usage'].get('inputTokens', 0):,} input and "
                f"{report['usage'].get('outputTokens', 0):,} output"
            )
    rate = report["pass_rate"]
    score = f"{report['passed']}/{report['scored']} ({rate:.1%})" if rate is not None else "Unavailable"
    lines.extend([
        f"- Case accuracy: {score}",
        f"- Cases scored: {report['scored']}/{report['total']}",
        f"- Cases interrupted by an AWS error: {report['provider_errors']}",
        f"- Cases skipped after a blocking AWS error: {report['not_run']}",
        "",
        "A case passes when all its tool, budget, and answer checks pass. "
        "Answer checks test specified evidence and forbidden claims. "
        "AWS access and transport failures are excluded from the accuracy denominator.",
        "",
        "## Results by metric",
        "",
    ])
    for metric, summary in report["by_metric"].items():
        scored = summary.get("pass", 0) + summary.get("fail", 0)
        value = f"{summary['passed']}/{scored} passed" if scored else "No cases scored"
        lines.append(f"- {metric.replace('_', ' ').capitalize()} \u2014 {value}")
    if note := report.get("scoring_note"):
        lines.extend(["", note])
    lines.extend(["", "## Case details", ""])
    for case in report["cases"]:
        status = case["status"].replace("_", " ").upper()
        lines.append(f"### {status} \u2014 {case['id']}")
        lines.append("")
        if case["status"] == "provider_error":
            lines.extend(f"- AWS error: {code}" for code in dict.fromkeys(case["provider_errors"]))
        elif case["failures"]:
            lines.extend(f"- {failure}" for failure in case["failures"])
        else:
            lines.append("- All assertions passed.")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Call the actual Bedrock model.")
    parser.add_argument("--model-id", help="Override BEDROCK_MODEL_ID in live mode.")
    parser.add_argument("--region", help="Override AWS_REGION in live mode.")
    parser.add_argument("--env-file", type=Path, default=PROJECT_ROOT / "backend" / ".env")
    parser.add_argument("--dataset", type=Path, default=DATASET_PATH)
    parser.add_argument("--output-dir", type=Path, default=REPORT_DIR)
    args = parser.parse_args()
    if not args.live and (args.model_id or args.region):
        parser.error("--model-id and --region require --live")

    model_id = region = None
    if args.live:
        load_dotenv(args.env_file)
        model_id = args.model_id or os.getenv("BEDROCK_MODEL_ID")
        region = args.region or os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
        if not model_id or not region:
            parser.error("Live mode requires BEDROCK_MODEL_ID and AWS_REGION or their CLI overrides.")

    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report = evaluate_dataset(args.dataset, model_id=model_id, region=region)
    report["started_at"] = started_at
    report["dataset_sha256"] = hashlib.sha256(args.dataset.read_bytes()).hexdigest()
    suffix = ""
    if model_id:
        safe_model = "".join(char if char.isascii() and (char.isalnum() or char in "-_.") else "-" for char in model_id)
        suffix = f"-live-{safe_model}"
    stem = f"evaluation-report{suffix}"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / f"{stem}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (args.output_dir / f"{stem}.md").write_text(markdown(report), encoding="utf-8")
    print(f"{report['passed']}/{report['scored']} cases passed; report: {args.output_dir / stem}")
    return int(bool(report["provider_errors"] or not report["scored"]))


if __name__ == "__main__":
    raise SystemExit(main())
