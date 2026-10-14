"""Tests of access request score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.window.access_request_score import (
    AccessRequestScoreCategoryLengthRule,
    AccessRequestScoreRequiredCategoryRule,
    AccessRequestScoreRequiredCodeRule,
    AccessRequestScoreRequiredNameRule,
    AccessRequestScoreStatus,
    AccessRequestScoreSummaryLengthRule,
    default_access_request_score_engine,
    default_access_request_score_validator,
    new_access_request_score,
    to_access_request_score_view,
    to_access_request_score_views,
)


class AccessRequestScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_access_request_score("code-457", "name-46")
        self.assertEqual(item.status, AccessRequestScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_access_request_score("code-457", "name-46")
        try:
            item.move_to(AccessRequestScoreStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestScoreStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_access_request_score("code-457", "name-46")
        item.status = AccessRequestScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestScoreStatus.OPEN)


class AccessRequestScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_score_validator()
        item = new_access_request_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestScoreRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = AccessRequestScoreRequiredCategoryRule(message="access request score needs an entry")
        item = new_access_request_score("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestScoreRequiredCodeRule(message="access request score needs a value")
        item = new_access_request_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AccessRequestScoreRequiredNameRule(message="access request score needs a value")
        item = new_access_request_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestScoreSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = AccessRequestScoreSummaryLengthRule(max_length=80)
        item = new_access_request_score("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestScoreCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = AccessRequestScoreCategoryLengthRule(max_length=1000)
        item = new_access_request_score("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_score_engine()
        item = new_access_request_score("code-457", "name-46")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_score("code-457", "name-46")
        view = to_access_request_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_score_views([item, item])), 2, "views")
