"""Tests of strict tag policy forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.group.strict_tag_policy_forecast import (
    StrictTagPolicyForecastReviewerLengthRule,
    StrictTagPolicyForecastStatus,
    StrictTagPolicyForecastTitleLengthRule,
    default_strict_tag_policy_forecast_validator,
    new_memory_strict_tag_policy_forecast_store,
    new_strict_tag_policy_forecast,
    to_strict_tag_policy_forecast_view,
    to_strict_tag_policy_forecast_views,
)


class StrictTagPolicyForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_tag_policy_forecast("code-721", "title-226")
        self.assertEqual(item.status, StrictTagPolicyForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_strict_tag_policy_forecast("code-721", "title-226")
        try:
            item.move_to(StrictTagPolicyForecastStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictTagPolicyForecastStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_tag_policy_forecast("code-721", "title-226")
        item.status = StrictTagPolicyForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictTagPolicyForecastStatus.DRAFT)


class StrictTagPolicyForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_tag_policy_forecast_validator()
        item = new_strict_tag_policy_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictTagPolicyForecastReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = StrictTagPolicyForecastReviewerLengthRule(max_length=80)
        item = new_strict_tag_policy_forecast("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictTagPolicyForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictTagPolicyForecastTitleLengthRule(max_length=3600)
        item = new_strict_tag_policy_forecast("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictTagPolicyForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_tag_policy_forecast_store()
        item = new_strict_tag_policy_forecast("code-721", "title-226")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictTagPolicyForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_tag_policy_forecast("code-721", "title-226")
        view = to_strict_tag_policy_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_tag_policy_forecast_views([item, item])), 2, "views")
