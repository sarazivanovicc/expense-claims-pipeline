"""Compare results.csv with the expected answers in tests/expected.csv.

Run it after a change of the prompt or the model. Exits with code 1 if anything differs.
"""
import csv
import sys
from pathlib import Path

from rules import NOT_ANALYSED

ROOT = Path(__file__).parent
FIELDS = ("category", "amount_eur", "decision")


def load(path):
    with open(path, encoding="utf-8-sig", newline="") as file:
        return {row["id"]: row for row in csv.DictReader(file)}


def main():
    results = load(sys.argv[1] if len(sys.argv) > 1 else ROOT / "results.csv")
    expected = load(ROOT / "tests" / "expected.csv")
    differences = 0
    missing = []
    for claim_id, row in expected.items():
        if claim_id not in results:
            missing.append(claim_id)
            continue
        result = results[claim_id]
        if NOT_ANALYSED in result["reasoning"]:
            differences += 1
            print(f"claim {claim_id}: was not analysed by the AI")
            continue
        for field in FIELDS:
            if result[field] != row[field]:
                differences += 1
                print(f"claim {claim_id}: {field} is {result[field]}, expected {row[field]} ({row['note']})")
    print(f"{len(expected) - len(missing)} claims compared, {differences} differences")
    if missing:
        print(f"{len(missing)} claims are not in the results: {', '.join(missing)}")
    sys.exit(1 if differences or missing else 0)


if __name__ == "__main__":
    main()
