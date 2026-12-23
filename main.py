"""Expense claims pipeline: claims.csv + PDF documents -> results.csv"""
import argparse
import csv
import json
import os
from pathlib import Path

from pypdf import PdfReader

import ai

ROOT = Path(__file__).parent
DATA = ROOT / "data"
COLUMNS = ["id", "category", "amount_eur", "decision", "reasoning"]


def load_env(path):
    """Read KEY=value lines. Variables already set in the shell win."""
    if not path.exists():
        return
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        value = value.strip().strip("\"'")
        if separator and value and not name.lstrip().startswith("#"):
            values[name.strip()] = value
    for name, value in values.items():
        os.environ.setdefault(name, value)


def load_claims(path):
    with open(path, encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def read_pdf(path):
    return "\n".join(page.extract_text() for page in PdfReader(path).pages).strip()


def main_category(facts):
    """The category with the largest total amount on the document."""
    totals = {}
    for item in facts["line_items"]:
        totals[item["category"]] = totals.get(item["category"], 0) + abs(item["amount"])
    return max(totals, key=totals.get)


def process(claim, policy):
    document = read_pdf(DATA / "documents" / claim["document"])
    facts = ai.analyse(claim["description"], document, policy)
    return {
        "id": claim["id"],
        "category": main_category(facts),
        "amount_eur": f"{facts['total']:.2f}",
        "decision": "MANUAL_REVIEW",
        "reasoning": f"Policy rules are not applied yet. {facts['purpose_reason']}",
    }


def save_results(path, results):
    with open(path, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", help="process only these claims, for example 1,13,33")
    parser.add_argument("--output", default=ROOT / "results.csv", type=Path)
    args = parser.parse_args()

    load_env(ROOT / ".env")
    policy = json.loads((DATA / "policy.json").read_text(encoding="utf-8"))
    claims = load_claims(DATA / "claims.csv")
    if args.ids:
        wanted = args.ids.split(",")
        claims = [claim for claim in claims if claim["id"] in wanted]

    results = []
    for claim in claims:
        result = process(claim, policy)
        results.append(result)
        print(f"{result['id']:>3}  {result['category']:<13} {result['amount_eur']:>8}  {result['decision']}")
    save_results(args.output, results)
    print(f"Saved {len(results)} results to {args.output}")


if __name__ == "__main__":
    main()
