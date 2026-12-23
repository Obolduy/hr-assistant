import argparse
import json
import sys
from pathlib import Path

from core.config import ROOT

THRESHOLDS = ROOT / "evals" / "thresholds.json"
METRICS = ("outcome_pass", "tool_hit_rate", "schema_validity", "refusal_accuracy")
LAST = ROOT / "runs" / "evals" / "last"


def verdict(metrics: dict, thresholds: dict) -> tuple[bool, list[str]]:
    lines, passed = [], True
    for name in METRICS:
        actual, minimum = metrics.get(name), thresholds.get(name)
        ok = actual is not None and minimum is not None and actual >= minimum
        passed = passed and ok
        lines.append(f"[{'ok  ' if ok else 'FAIL'}] {name} {actual}, порог {minimum}")
    return passed, lines


def check(run: Path) -> bool:
    metrics = json.loads((run / "metrics.json").read_text(encoding="utf-8"))["metrics"]
    passed, lines = verdict(metrics, json.loads(THRESHOLDS.read_text(encoding="utf-8")))
    print("\n".join(lines))
    print("гейт: пропустить" if passed else "гейт: красный, выпуск остановлен")
    return passed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, default=LAST)
    args = parser.parse_args()
    if not (args.run / "metrics.json").exists():
        raise SystemExit("нет прогона, сначала make eval")
    sys.exit(0 if check(args.run) else 1)


if __name__ == "__main__":
    main()
