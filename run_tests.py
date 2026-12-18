"""Cross-platform Python test entry script for 琢磨 Zhuomo."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from tests.golden.generator import evaluate_golden_suite  # noqa: E402


def main() -> int:
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern="test_*.py", top_level_dir=str(ROOT))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)

    with tempfile.TemporaryDirectory() as tmp:
        golden = evaluate_golden_suite(Path(tmp))

    print("\n=== Golden Benchmark Summary ===")
    print(f"Cases: {golden['cases']}")
    print(f"Clean-board False Positives: {golden['clean_false_positives']}")
    print(f"Instance TP/FP/FN: {golden['tp']}/{golden['fp']}/{golden['fn']} | Rules: {golden['covered_rules']}")
    print(f"Precision: {golden['precision'] * 100:.1f}%")
    for detail in golden["details"]:
        if not detail["pass"]:
            print(detail)
    print(f"Defect Recall: {golden['recall'] * 100:.1f}%")
    print(f"All Exact Match: {golden['all_exact_match']}")

    ok = result.wasSuccessful() and golden["clean_false_positives"] == 0 and golden["recall"] >= 0.90 and golden["all_exact_match"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
