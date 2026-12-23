import json
import unittest
from pathlib import Path

from rules import decide, find_duplicates, main_category

POLICY = json.loads((Path(__file__).parent.parent / "data" / "policy.json").read_text(encoding="utf-8"))


def item(category, amount, **changes):
    return {
        "description": f"Some {category}", "amount": amount, "category": category,
        "is_alcohol": False, "is_personal": False, "nights": 0, "transport_type": "none", **changes,
    }


def facts(*items, **changes):
    return {
        "vendor": "Shop", "document_number": "1/2026", "currency": "EUR",
        "total": round(sum(i["amount"] for i in items), 2), "is_credit_note": False,
        "line_items": list(items), "client_name": "",
        "purpose_reason": "It fits.", "business_purpose": "clear", **changes,
    }


class DecideTest(unittest.TestCase):
    def check(self, expected, document, description="Work", claimed=None, duplicates=()):
        amount = document["total"] if claimed is None else claimed
        claim = {"amount_eur": str(amount), "description": description}
        decision, reasoning = decide(claim, document, list(duplicates), POLICY)
        self.assertEqual(decision, expected, reasoning)
        if decision == "MANUAL_REVIEW":
            self.assertIn("The reviewer should check", reasoning)
        return reasoning

    def test_meal_limit(self):
        self.check("APPROVED", facts(item("meal", 30)))
        self.check("REJECTED", facts(item("meal", 30.01)))

    def test_client_meal_limit(self):
        for amount, expected in ((80, "APPROVED"), (80.01, "REJECTED")):
            self.check(expected, facts(item("meal", amount), client_name="Beta Ltd"), "Lunch with Beta Ltd")

    def test_client_name_must_be_in_the_claim(self):
        self.check("REJECTED", facts(item("meal", 60), client_name="Invented Ltd"), "Lunch with client")

    def test_accommodation_limit_is_per_night(self):
        self.check("APPROVED", facts(item("accommodation", 240, nights=2)))
        self.check("REJECTED", facts(item("accommodation", 240.02, nights=2)))
        self.check("REJECTED", facts(item("accommodation", 80, nights=1), item("accommodation", 150, nights=1)))
        self.check("MANUAL_REVIEW", facts(item("accommodation", 100)))

    def test_hotel_bill_with_dinner_is_checked_by_line(self):
        document = facts(item("accommodation", 110, nights=1), item("meal", 20), item("transport", 10))
        self.check("APPROVED", document)

    def test_purchases_up_to_200(self):
        self.check("APPROVED", facts(item("equipment", 200)))
        self.check("MANUAL_REVIEW", facts(item("software", 200.01)))
        self.check("MANUAL_REVIEW", facts(item("equipment", 150), item("software", 100)))

    def test_alcohol_and_personal_items(self):
        self.check("REJECTED", facts(item("meal", 10, is_alcohol=True)))
        self.check("REJECTED", facts(item("equipment", 10, is_personal=True), business_purpose="suspicious"))

    def test_transport(self):
        self.check("APPROVED", facts(item("transport", 30, transport_type="public"), business_purpose="unclear"))
        self.check("APPROVED", facts(item("transport", 12, transport_type="taxi")))
        self.check("MANUAL_REVIEW", facts(item("transport", 12, transport_type="taxi"), business_purpose="suspicious"))

    def test_unclear_purpose(self):
        self.check("MANUAL_REVIEW", facts(item("services", 60), business_purpose="unclear"))

    def test_amount_must_match(self):
        self.check("REJECTED", facts(item("transport", 10, transport_type="public")), claimed=30)

    def test_duplicate_goes_to_review_and_keeps_other_problems(self):
        reasoning = self.check("MANUAL_REVIEW", facts(item("meal", 40)), duplicates=["7"])
        self.assertIn("claim 7", reasoning)
        self.assertIn("over the 30 EUR limit", reasoning)

    def test_credit_note(self):
        self.check("MANUAL_REVIEW", facts(item("equipment", -20), is_credit_note=True))
        self.check("MANUAL_REVIEW", facts(item("equipment", -20)))

    def test_untrusted_amounts(self):
        self.check("MANUAL_REVIEW", facts(item("meal", 10), currency="USD"))
        self.check("MANUAL_REVIEW", facts(item("meal", 10), total=15))

    def test_other_items_have_no_rule(self):
        self.check("MANUAL_REVIEW", facts(item("other", 10)))
        self.check("MANUAL_REVIEW", facts(item("equipment", 60), item("other", 50)))

    def test_client_name_is_compared_by_words(self):
        self.check("REJECTED", facts(item("meal", 60), client_name="client"), "Lunch with client")
        self.check("APPROVED", facts(item("meal", 60), client_name="Beta Ltd."), "Lunch with client, Beta Ltd")

    def test_room_supplement_without_nights(self):
        self.check("MANUAL_REVIEW", facts(item("accommodation", 120, nights=1), item("accommodation", 60)))

    def test_meals_on_a_longer_stay(self):
        self.check("MANUAL_REVIEW", facts(item("accommodation", 200, nights=2), item("meal", 20), item("meal", 20)))

    def test_bus_and_taxi_on_one_document(self):
        bus = item("transport", 5, transport_type="public")
        taxi = item("transport", 50, transport_type="taxi")
        self.check("MANUAL_REVIEW", facts(bus, taxi, business_purpose="unclear"))

    def test_public_transport_does_not_claim_a_clear_purpose(self):
        reasoning = self.check(
            "APPROVED", facts(item("transport", 5, transport_type="public"), business_purpose="suspicious"))
        self.assertNotIn("purpose", reasoning)

    def test_duplicate_is_reported_with_other_doubts(self):
        for document in (
            facts(item("equipment", 450), business_purpose="suspicious"),
            facts(item("meal", 10), currency="USD"),
            facts(item("meal", 10), total=15),
        ):
            reasoning = self.check("MANUAL_REVIEW", document, duplicates=["7"])
            self.assertIn("claim 7", reasoning)
        reasoning = self.check("MANUAL_REVIEW", facts(item("equipment", 450)), duplicates=["7"])
        self.assertIn("over the 200 EUR limit", reasoning)

    def test_claimed_amount_is_not_a_number(self):
        for amount in ("", "1,200.00", "nan"):
            self.check("MANUAL_REVIEW", facts(item("meal", 10)), claimed=amount)


class DocumentTest(unittest.TestCase):
    def test_largest_total_wins_not_largest_line(self):
        document = facts(item("equipment", 50), item("software", 30), item("software", 30))
        self.assertEqual(main_category(document), "software")

    def test_duplicates_by_text_or_number(self):
        same_number = facts(item("meal", 5), document_number="9/2026")
        found = find_duplicates({
            "1": ("Same  text", None),
            "2": ("Same\ntext", None),
            "3": ("Scan A", same_number),
            "4": ("Scan B", same_number),
            "5": ("Unique", None),
            "6": ("", None),
            "7": ("", None),
        })
        self.assertEqual(found, {"1": ["2"], "2": ["1"], "3": ["4"], "4": ["3"], "5": [], "6": [], "7": []})


if __name__ == "__main__":
    unittest.main()
