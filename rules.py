"""Expense policy in code. Takes the facts found by the AI and makes the final decision.

REJECTED       a rule is certainly broken
MANUAL_REVIEW  the policy asks for it, or the facts are not clear enough to decide
APPROVED       everything else
"""
import math
import re

APPROVED = "APPROVED"
REJECTED = "REJECTED"
MANUAL_REVIEW = "MANUAL_REVIEW"

PURCHASES = ("equipment", "software", "services")
NOT_ANALYSED = "the category is not known and the amount is copied from the claim"
NOT_A_CLIENT_NAME = {"a", "the", "our", "client", "clients", "customer", "customers"}


def is_eur(facts):
    return facts["currency"].strip().upper() in ("EUR", "€")


def claimed_amount(claim):
    """The amount from the claim, or None if it is not a number."""
    try:
        amount = float(claim["amount_eur"])
    except (TypeError, ValueError):
        return None
    return amount if math.isfinite(amount) else None


def names_client(client, description):
    """True if the description really contains this name, ignoring case and punctuation."""
    name = re.findall(r"\w+", client.lower())
    words = re.findall(r"\w+", description.lower())
    return bool(set(name) - NOT_A_CLIENT_NAME) and f" {' '.join(name)} " in f" {' '.join(words)} "


def totals_by_category(facts):
    totals = {}
    for item in facts["line_items"]:
        totals[item["category"]] = totals.get(item["category"], 0) + item["amount"]
    return {category: round(total, 2) for category, total in totals.items()}


def main_category(facts):
    """The category with the largest total amount on the document."""
    totals = totals_by_category(facts)
    return max(totals, key=lambda category: abs(totals[category]))


def find_duplicates(documents):
    """Map each claim id to the other claims that contain the same document.

    documents: {claim id: (document text, facts or None)}
    """
    claims_by_key = {}
    for claim_id, (text, facts) in documents.items():
        keys = []
        if text:
            keys.append(("text", " ".join(text.split())))
        if facts and facts["document_number"].strip():
            vendor = facts["vendor"].strip().lower()
            keys.append(("number", vendor, facts["document_number"].strip().lower()))
        for key in keys:
            claims_by_key.setdefault(key, []).append(claim_id)

    duplicates = {claim_id: [] for claim_id in documents}
    for claim_ids in claims_by_key.values():
        for claim_id in claim_ids:
            for other in claim_ids:
                if other != claim_id and other not in duplicates[claim_id]:
                    duplicates[claim_id].append(other)
    return duplicates


def duplicate_problems(duplicates):
    if not duplicates:
        return []
    return [(
        f"The same document was also submitted in claim {', '.join(duplicates)}",
        "which of these claims is valid, so it is paid only once",
    )]


def join_sentences(parts):
    """Join parts into one sentence: only the first one keeps its capital letter."""
    return "; ".join(part if index == 0 else part[0].lower() + part[1:] for index, part in enumerate(parts))


def manual_review(problems):
    """problems: list of (what is wrong, what the reviewer should check)"""
    wrong = join_sentences([problem for problem, _ in problems])
    checks = " and ".join(check for _, check in problems if check)
    return MANUAL_REVIEW, f"{wrong}. The reviewer should check {checks}."


def decide(claim, facts, duplicates, policy):
    """Return (decision, reasoning) for one claim."""
    limits = policy["limits"]
    items = facts["line_items"]
    totals = totals_by_category(facts)
    total = round(facts["total"], 2)
    claimed = claimed_amount(claim)

    must_review = []  # goes to a person, whatever else is true
    broken = []       # rules that are certainly broken
    unclear = []      # not enough information to decide
    passed = []       # facts that support an approval

    # Duplicates and credit notes always go to a person.
    must_review += duplicate_problems(duplicates)
    if facts["is_credit_note"] or total < 0:
        must_review.append((
            f"This is a credit note for {total:.2f} EUR",
            "which earlier expense it refers to and whether that was reimbursed",
        ))

    # Without reliable EUR amounts the limits below cannot be checked.
    if not is_eur(facts):
        return manual_review(must_review + [(
            f"The document is in {facts['currency'] or 'an unknown currency'}, so the amount is copied from the claim",
            "the exchange rate and the amount in EUR",
        )])
    items_total = round(sum(item["amount"] for item in items), 2)
    if items_total != total:
        return manual_review(must_review + [(
            f"The line items add up to {items_total:.2f} EUR but the document total is {total:.2f} EUR",
            "the amounts on the document",
        )])

    # The claim must match the document.
    if claimed is None:
        must_review.append(("The claimed amount is missing or is not a number", "the amount in the claim"))
    elif round(claimed, 2) != total:
        broken.append(f"The claimed amount is {claimed:.2f} EUR but the document total is {total:.2f} EUR")

    # Items that are never reimbursed.
    alcohol = [item["description"] for item in items if item["is_alcohol"]]
    if alcohol:
        broken.append(f"Alcohol is not reimbursed ({', '.join(alcohol)})")
    personal = [item["description"] for item in items if item["is_personal"]]
    if personal:
        broken.append(f"Personal expenses are not reimbursed ({', '.join(personal)})")

    # Limits by category.
    if "meal" in totals:
        client = facts["client_name"].strip()
        has_client = names_client(client, claim["description"])
        limit = limits["client_meal"] if has_client else limits["meal"]
        cost = f"{f'Meal with client {client}' if has_client else 'Meal without a named client'} costs {totals['meal']:.2f} EUR"
        if totals["meal"] <= limit:
            passed.append(f"{cost}, within the {limit} EUR limit")
        elif sum(item["nights"] for item in items) >= 2:
            unclear.append((
                f"{cost} in total, over the {limit} EUR limit, but the stay covers several days",
                "whether each meal is within the limit",
            ))
        else:
            broken.append(f"{cost}, over the {limit} EUR limit")

    if "accommodation" in totals:
        limit = limits["accommodation_per_night"]
        stays = [item for item in items if item["category"] == "accommodation"]
        price = max((item["amount"] / item["nights"] for item in stays if item["nights"] > 0), default=0)
        if round(price, 2) > limit:
            broken.append(f"Accommodation costs {price:.2f} EUR per night, over the {limit} EUR limit")
        elif any(item["nights"] <= 0 for item in stays):
            unclear.append((
                "The number of nights is not stated for every accommodation item",
                "the full price per night",
            ))
        else:
            passed.append(f"Accommodation costs {price:.2f} EUR per night, within the {limit} EUR limit")

    purchases = round(sum(totals.get(category, 0) for category in PURCHASES), 2)
    if any(category in totals for category in PURCHASES):
        limit = limits["auto_approve_purchases"]
        names = ", ".join(category for category in PURCHASES if category in totals)
        cost = f"The total for {names} is {purchases:.2f} EUR"
        if purchases > limit:
            unclear.append((
                f"{cost}, over the {limit} EUR limit for automatic approval",
                "whether this purchase was needed and agreed in advance",
            ))
        else:
            passed.append(f"{cost}, within the {limit} EUR limit")

    if "other" in totals:
        unclear.append((
            f"The policy has no rule for some of the items ({totals['other']:.2f} EUR)",
            "whether these items can be reimbursed",
        ))

    # Business purpose. Only public transport is approved without it.
    if all(item["transport_type"] == "public" for item in items) and set(totals) == {"transport"}:
        passed.append("Public transport is always approved")
    elif facts["business_purpose"] != "clear":
        unclear.append((
            f"The business purpose is {facts['business_purpose']}: {facts['purpose_reason'].strip().rstrip('.')}",
            "what the expense was for by asking the employee",
        ))
    else:
        passed.append("The business purpose is clear")

    if must_review:
        return manual_review(must_review + unclear + [(problem, "") for problem in broken])
    if broken:
        return REJECTED, join_sentences(broken) + "."
    if unclear:
        return manual_review(unclear)
    return APPROVED, join_sentences(passed) + ". The claimed amount matches the document."
