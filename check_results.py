"""Compare results.csv with the hand-labelled answers in tests/expected.csv.

Run it after a change of the prompt or the model. Exits with code 1 if anything differs.
"""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).parent
FIELDS = ("category", "amount_eur", "decision")


def load(path):
    with open(path, encoding="utf-8", newline="") as file:
        return {row["id"]: row for row in csv.DictReader(file)}


def main():
    results = load(sys.argv[1] if len(sys.argv) > 1 else ROOT / "results.csv")
    expected = load(ROOT / "tests" / "expected.csv")
    differences = 0
    for claim_id, row in expected.items():
        result = results.get(claim_id)
        for field in FIELDS:
            actual = result[field] if result else "missing"
            if actual != row[field]:
                differences += 1
                print(f"claim {claim_id}: {field} is {actual}, expected {row[field]} ({row['note']})")
    print(f"{len(expected)} claims compared, {differences} differences")
    sys.exit(1 if differences else 0)


if __name__ == "__main__":
    main()
