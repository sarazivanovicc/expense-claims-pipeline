"""Expense claims pipeline: claims.csv + PDF documents -> results.csv"""
import argparse
import csv
import json
import os
import sys
from pathlib import Path

from pypdf import PdfReader

import ai
import rules

ROOT = Path(__file__).parent
DATA = ROOT / "data"
COLUMNS = ["id", "category", "amount_eur", "decision", "reasoning"]
MAX_FAILURES_IN_A_ROW = 3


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
    """Return the text of the PDF, or an empty string if it cannot be read."""
    try:
        return "\n".join(page.extract_text() for page in PdfReader(path).pages).strip()
    except Exception as error:  # one damaged file must not stop the other claims
        print(f"     cannot read {path.name}: {error}")
        return ""


def analyse_claims(claims, texts, policy, use_cache):
    """Ask the AI about every claim. Returns ({id: facts}, {id: problem})."""
    facts, problems = {}, {}
    failures_in_a_row = 0
    for claim in claims:
        claim_id = claim["id"]
        if not texts[claim_id]:
            problems[claim_id] = "The PDF could not be read"
        elif failures_in_a_row >= MAX_FAILURES_IN_A_ROW:
            problems[claim_id] = "The AI service was not available"
        else:
            print(f"{claim_id:>3}  analysing {claim['document']}")
            try:
                facts[claim_id] = ai.analyse(claim["description"], texts[claim_id], policy, use_cache)
                failures_in_a_row = 0
            except ai.AIError as error:
                print(f"     failed: {error}")
                problems[claim_id] = "The AI analysis did not succeed"
                failures_in_a_row += 1
    return facts, problems


def build_result(claim, facts, problem, duplicates, policy):
    if facts:
        category = rules.main_category(facts)
        amount = facts["total"]
        decision, reasoning = rules.decide(claim, facts, duplicates, policy)
    else:
        # Safe fallback: never approve or reject without the facts.
        category = "other"
        amount = float(claim["amount_eur"])
        decision, reasoning = rules.manual_review([(
            f"{problem}, so the category is not known and the amount is copied from the claim",
            "the whole document by hand",
        )])
    return {
        "id": claim["id"],
        "category": category,
        "amount_eur": f"{amount:.2f}",
        "decision": decision,
        "reasoning": reasoning,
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
    parser.add_argument("--no-cache", action="store_true", help="ask the AI again even if an answer is saved")
    args = parser.parse_args()

    load_env(ROOT / ".env")
    if not os.environ.get("GEMINI_API_KEY"):
        sys.exit("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")

    policy = json.loads((DATA / "policy.json").read_text(encoding="utf-8"))
    all_claims = load_claims(DATA / "claims.csv")
    wanted = args.ids.split(",") if args.ids else [claim["id"] for claim in all_claims]
    claims = [claim for claim in all_claims if claim["id"] in wanted]

    # All documents are read even with --ids, because duplicates can be in any claim.
    texts = {claim["id"]: read_pdf(DATA / "documents" / claim["document"]) for claim in all_claims}
    facts, problems = analyse_claims(claims, texts, policy, use_cache=not args.no_cache)
    duplicates = rules.find_duplicates({
        claim_id: (text, facts.get(claim_id)) for claim_id, text in texts.items()
    })

    results = [
        build_result(claim, facts.get(claim["id"]), problems.get(claim["id"]), duplicates[claim["id"]], policy)
        for claim in claims
    ]
    save_results(args.output, results)

    print()
    for result in results:
        print(f"{result['id']:>3}  {result['category']:<13} {result['amount_eur']:>8}  {result['decision']}")
    print(f"Saved {len(results)} results to {args.output}")
    if problems:
        print(f"Warning: {len(problems)} claims were not analysed by the AI and need manual review.")


if __name__ == "__main__":
    main()
