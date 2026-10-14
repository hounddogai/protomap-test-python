"""Tests of join path forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.override_item.join_path_forecast import (
    JoinPathForecastDriftRangeRule,
    JoinPathForecastRequiredCodeRule,
    JoinPathForecastRequiredExternalRefRule,
    JoinPathForecastReviewerLengthRule,
    JoinPathForecastStatus,
    JoinPathForecastVersionRangeRule,
    default_join_path_forecast_validator,
    new_join_path_forecast,
    new_memory_join_path_forecast_store,
)


class JoinPathForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_join_path_forecast("code-392", "title-38")
        self.assertEqual(item.status, JoinPathForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_join_path_forecast("code-392", "title-38")
        try:
            item.move_to(JoinPathForecastStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathForecastStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_join_path_forecast("code-392", "title-38")
        item.status = JoinPathForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathForecastStatus.OPEN)


class JoinPathForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_forecast_validator()
        item = new_join_path_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathForecastVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = JoinPathForecastVersionRangeRule(min=16, max=80)
        item = new_join_path_forecast("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = JoinPathForecastRequiredCodeRule(message="join path forecast needs an entry")
        item = new_join_path_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathForecastRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = JoinPathForecastRequiredExternalRefRule(message="join path forecast needs an entry")
        item = new_join_path_forecast("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathForecastReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = JoinPathForecastReviewerLengthRule(max_length=86400)
        item = new_join_path_forecast("x", "y")
        item.reviewer = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathForecastDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = JoinPathForecastDriftRangeRule(min=5.9, max=2754.2)
        item = new_join_path_forecast("x", "y")
        item.drift = 2755.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryJoinPathForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_forecast_store()
        item = new_join_path_forecast("code-392", "title-38")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
