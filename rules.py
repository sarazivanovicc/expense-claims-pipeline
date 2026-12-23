"""Expense policy in code. Takes the facts found by the AI and makes the final decision.

REJECTED       a rule is certainly broken
MANUAL_REVIEW  the policy asks for it, or the facts are not clear enough to decide
APPROVED       everything else
"""
APPROVED = "APPROVED"
REJECTED = "REJECTED"
MANUAL_REVIEW = "MANUAL_REVIEW"

PURCHASES = ("equipment", "software", "services")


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


def manual_review(problems):
    """problems: list of (what is wrong, what the reviewer should check)"""
    wrong = "; ".join(problem for problem, _ in problems)
    checks = " and ".join(check for _, check in problems if check)
    return MANUAL_REVIEW, f"{wrong}. The reviewer should check {checks}."


def decide(claim, facts, duplicates, policy):
    """Return (decision, reasoning) for one claim."""
    limits = policy["limits"]
    totals = totals_by_category(facts)
    total = facts["total"]
    claimed = float(claim["amount_eur"])

    # 1. The facts themselves cannot be trusted or compared.
    if facts["currency"].strip().upper() != "EUR":
        return manual_review([(
            f"The document is in {facts['currency'] or 'an unknown currency'}, so the EUR amount is not confirmed",
            "the exchange rate and the amount in EUR",
        )])
    items_total = round(sum(item["amount"] for item in facts["line_items"]), 2)
    if items_total != round(total, 2):
        return manual_review([(
            f"The line items add up to {items_total:.2f} EUR but the document total is {total:.2f} EUR",
            "the amounts on the document",
        )])

    # 2. The policy sends these to a person, whatever else is true.
    must_review = []
    if facts["is_credit_note"] or total < 0:
        must_review.append((
            f"This is a credit note for {total:.2f} EUR",
            "which earlier expense it refers to and whether that was reimbursed",
        ))
    if duplicates:
        others = ", ".join(duplicates)
        must_review.append((
            f"The same document ({facts['document_number']}) was also submitted in claim {others}",
            "which of these claims is valid, so it is paid only once",
        ))

    # 3. Rules that are certainly broken, and facts that support an approval.
    broken = []
    passed = []
    if round(claimed - total, 2) != 0:
        broken.append(f"The claimed amount is {claimed:.2f} EUR but the document total is {total:.2f} EUR")

    alcohol = [item["description"] for item in facts["line_items"] if item["is_alcohol"]]
    if alcohol:
        broken.append(f"Alcohol is not reimbursed ({', '.join(alcohol)})")
    personal = [item["description"] for item in facts["line_items"] if item["is_personal"]]
    if personal:
        broken.append(f"Personal expenses are not reimbursed ({', '.join(personal)})")

    if "meal" in totals:
        client = facts["client_name"].strip()
        # The higher limit needs a client name that the employee really wrote.
        has_client = bool(client) and client.lower() in claim["description"].lower()
        limit = limits["client_meal"] if has_client else limits["meal"]
        label = f"Meal with client {client}" if has_client else "Meal without a named client"
        if totals["meal"] > limit:
            broken.append(f"{label} costs {totals['meal']:.2f} EUR, over the {limit} EUR limit")
        else:
            passed.append(f"{label} costs {totals['meal']:.2f} EUR, within the {limit} EUR limit")

    # 4. Not clear enough to decide.
    unclear = []
    if "accommodation" in totals:
        limit = limits["accommodation_per_night"]
        prices = [
            item["amount"] / item["nights"]
            for item in facts["line_items"]
            if item["category"] == "accommodation" and item["nights"] > 0
        ]
        if not prices:
            unclear.append(("The number of nights is not known", "how many nights the stay covers"))
        elif round(max(prices), 2) > limit:
            broken.append(f"Accommodation costs {max(prices):.2f} EUR per night, over the {limit} EUR limit")
        else:
            passed.append(f"Accommodation costs {max(prices):.2f} EUR per night, within the {limit} EUR limit")

    purchases = round(sum(totals.get(category, 0) for category in PURCHASES), 2)
    if purchases > limits["auto_approve_purchases"]:
        unclear.append((
            f"Equipment, software and services cost {purchases:.2f} EUR, "
            f"over the {limits['auto_approve_purchases']} EUR limit for automatic approval",
            "whether this purchase was needed and agreed in advance",
        ))
    elif purchases:
        passed.append(
            f"Equipment, software and services cost {purchases:.2f} EUR, "
            f"within the {limits['auto_approve_purchases']} EUR limit"
        )

    only_public_transport = facts["transport_type"] == "public" and set(totals) == {"transport"}
    if only_public_transport:
        passed.append("Public transport is always approved")
    elif facts["business_purpose"] != "clear":
        unclear.append((
            f"The business purpose is {facts['business_purpose']}: {facts['purpose_reason'].strip().rstrip('.')}",
            "with the employee what the expense was for",
        ))
    elif "transport" in totals:
        passed.append("Transport is for business")

    if main_category(facts) == "other":
        unclear.append(("The policy has no rule for this type of expense", "whether it can be reimbursed"))

    if must_review:
        return manual_review(must_review + [(problem, "") for problem in broken])
    if broken:
        return REJECTED, "; ".join(broken) + "."
    if unclear:
        return manual_review(unclear)
    return APPROVED, "; ".join(passed) + ". The amount matches the document and the business purpose is clear."
