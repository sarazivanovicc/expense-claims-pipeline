import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import ai
import main

POLICY = json.loads((Path(__file__).parent.parent / "data" / "policy.json").read_text(encoding="utf-8"))
GOOD = {
    "vendor": "Bistro", "document_number": "1/2026", "currency": "EUR", "total": 10,
    "is_credit_note": False, "client_name": "",
    "purpose_reason": "Workday lunch.", "business_purpose": "clear",
    "line_items": [{
        "description": "Pasta", "amount": 10, "category": "meal",
        "is_alcohol": False, "is_personal": False, "nights": 0, "transport_type": "none",
    }],
}


def http_error(code):
    return urllib.error.HTTPError("url", code, "problem", {}, io.BytesIO(b"{}"))


class AITest(unittest.TestCase):
    """No test here uses the network: call_gemini is replaced with prepared answers."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for target, name, value in (
            (ai, "CACHE_DIR", Path(folder.name)),
            (ai.time, "sleep", lambda seconds: self.sleeps.append(seconds)),
            (ai, "_last_request", float("-inf")),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sleeps = []
        printer = patch("builtins.print")
        printer.start()
        self.addCleanup(printer.stop)

    def analyse(self, *answers):
        with patch.object(ai, "call_gemini", side_effect=answers) as self.model:
            return ai.analyse("Lunch", "Pasta 10.00", POLICY)

    def test_good_answer_is_saved_and_reused(self):
        self.assertEqual(self.analyse(json.dumps(GOOD)), GOOD)
        self.assertEqual(ai.saved_answer("Lunch", "Pasta 10.00", POLICY), GOOD)
        self.assertIsNone(ai.saved_answer("Dinner", "Pasta 10.00", POLICY))

    def test_damaged_saved_answer_is_ignored(self):
        self.analyse(json.dumps(GOOD))
        for path in ai.CACHE_DIR.iterdir():
            path.write_text('{"vendor": ', encoding="utf-8")
        self.assertIsNone(ai.saved_answer("Lunch", "Pasta 10.00", POLICY))

    def test_unexpected_response_shape(self):
        for response in ({"candidates": None}, {}, {"candidates": []}, {"candidates": [{"content": None}]}):
            body = io.BytesIO(json.dumps(response).encode())
            with patch("urllib.request.urlopen", return_value=body), self.assertRaises(ai.AIError):
                ai.analyse("Lunch", "Pasta 10.00", POLICY)

    def test_temporary_errors_are_retried(self):
        self.assertEqual(self.analyse(http_error(429), http_error(503), TimeoutError(), json.dumps(GOOD)), GOOD)
        self.assertEqual([s for s in self.sleeps if s in ai.RETRY_DELAYS], [5, 10, 20])

    def test_gives_up_after_all_attempts(self):
        with self.assertRaises(ai.AIError):
            self.analyse(*[http_error(503)] * 5)
        self.assertEqual(self.model.call_count, 5)

    def test_permanent_error_is_not_retried(self):
        with self.assertRaises(ai.AIError):
            self.analyse(http_error(400))
        self.assertEqual(self.model.call_count, 1)

    def test_invalid_answer_gets_one_more_try(self):
        self.assertEqual(self.analyse("not json", json.dumps(GOOD)), GOOD)
        for bad in (
            {**GOOD, "business_purpose": "maybe"},
            {**GOOD, "total": "10"},
            {**GOOD, "line_items": []},
            {"total": 10},
        ):
            with self.assertRaises(ai.AIError):
                self.analyse(json.dumps(bad), json.dumps(bad))

    def test_requests_are_spaced(self):
        self.analyse(json.dumps(GOOD))
        self.analyse(json.dumps(GOOD))
        self.assertGreater(self.sleeps[-1], 4)


class FallbackTest(unittest.TestCase):
    CLAIMS = [{"id": str(n), "description": "Lunch", "document": "x.pdf", "amount_eur": "10.00"} for n in range(1, 6)]

    def run_with(self, analyse, texts, saved=None):
        with patch.object(ai, "analyse", side_effect=analyse) as model, \
                patch.object(ai, "saved_answer", side_effect=lambda d, text, p: GOOD if text == saved else None), \
                patch("builtins.print"):
            facts, problems = main.analyse_claims(self.CLAIMS, texts, POLICY)
        return facts, problems, model.call_count

    def test_failed_claim_goes_to_review_and_the_rest_continue(self):
        texts = {"1": "", "2": "a", "3": "b", "4": "c", "5": "d"}
        facts, problems, _ = self.run_with([GOOD, ai.AIError("x"), GOOD, GOOD], texts)
        self.assertEqual(set(facts), {"2", "4", "5"})
        self.assertEqual(set(problems), {"1", "3"})
        result = main.build_result(self.CLAIMS[2], None, problems["3"], ["4"], POLICY)
        self.assertEqual((result["decision"], result["category"], result["amount_eur"]), ("MANUAL_REVIEW", "other", "10.00"))
        self.assertIn("claim 4", result["reasoning"])

    def test_stops_calling_when_the_service_is_down(self):
        texts = {claim["id"]: "text" for claim in self.CLAIMS}
        _, problems, calls = self.run_with(ai.AIServiceError("x"), texts)
        self.assertEqual((len(problems), calls), (5, 3))

    def test_saved_answers_are_used_when_the_service_is_down(self):
        texts = {"1": "a", "2": "b", "3": "c", "4": "saved", "5": "d"}
        facts, _, _ = self.run_with(ai.AIServiceError("x"), texts, saved="saved")
        self.assertEqual(set(facts), {"4"})

    def test_bad_answers_do_not_mean_the_service_is_down(self):
        texts = {claim["id"]: "text" for claim in self.CLAIMS}
        _, _, calls = self.run_with(ai.AIError("x"), texts)
        self.assertEqual(calls, 5)


if __name__ == "__main__":
    unittest.main()
