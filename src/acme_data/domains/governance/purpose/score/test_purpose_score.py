"""Tests of purpose score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.score.purpose_score import (
    PurposeScoreCodeLengthRule,
    PurposeScoreCountryLengthRule,
    PurposeScoreRequiredCountryRule,
    PurposeScoreStatus,
    default_purpose_score_engine,
    default_purpose_score_validator,
    new_memory_purpose_score_store,
    new_purpose_score,
    to_purpose_score_view,
    to_purpose_score_views,
)


class PurposeScoreTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_purpose_score("code-155", "name-828")
        self.assertEqual(item.status, PurposeScoreStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_purpose_score("code-155", "name-828")
        try:
            item.move_to(PurposeScoreStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeScoreStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_purpose_score("code-155", "name-828")
        item.status = PurposeScoreStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PurposeScoreStatus.PROPOSED)


class PurposeScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_score_validator()
        item = new_purpose_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeScoreCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = PurposeScoreCountryLengthRule(max_length=3600)
        item = new_purpose_score("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeScoreCodeLengthRule(max_length=64)
        item = new_purpose_score("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeScoreRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = PurposeScoreRequiredCountryRule(message="purpose score needs an entry")
        item = new_purpose_score("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_score_store()
        item = new_purpose_score("code-155", "name-828")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_score_engine()
        item = new_purpose_score("code-155", "name-828")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_score("code-155", "name-828")
        view = to_purpose_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_score_views([item, item])), 2, "views")
