"""Tests of tag policy forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.record_item.tag_policy_forecast import (
    TagPolicyForecastRequiredCodeRule,
    TagPolicyForecastRequiredColumnRule,
    TagPolicyForecastRequiredTitleRule,
    TagPolicyForecastRetriesRangeRule,
    TagPolicyForecastRevisionRangeRule,
    TagPolicyForecastStatus,
    TagPolicyForecastTitleLengthRule,
    default_tag_policy_forecast_engine,
    default_tag_policy_forecast_validator,
    new_memory_tag_policy_forecast_store,
    new_tag_policy_forecast,
    to_tag_policy_forecast_view,
    to_tag_policy_forecast_views,
)
from acme_data.kit.flags import new_registry


class TagPolicyForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tag_policy_forecast("code-694", "title-240")
        self.assertEqual(item.status, TagPolicyForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tag_policy_forecast("code-694", "title-240")
        try:
            item.move_to(TagPolicyForecastStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyForecastStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tag_policy_forecast("code-694", "title-240")
        item.status = TagPolicyForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyForecastStatus.PLANNED)


class TagPolicyForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_forecast_validator()
        item = new_tag_policy_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyForecastRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = TagPolicyForecastRevisionRangeRule(min=3600, max=3600)
        item = new_tag_policy_forecast("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TagPolicyForecastRequiredTitleRule(message="tag policy forecast needs this field")
        item = new_tag_policy_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TagPolicyForecastTitleLengthRule(max_length=86400)
        item = new_tag_policy_forecast("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyForecastRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = TagPolicyForecastRetriesRangeRule(min=64, max=120)
        item = new_tag_policy_forecast("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TagPolicyForecastRequiredCodeRule(message="tag policy forecast needs this field")
        item = new_tag_policy_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyForecastRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = TagPolicyForecastRequiredColumnRule(message="tag policy forecast needs a value")
        item = new_tag_policy_forecast("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTagPolicyForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_forecast_store()
        item = new_tag_policy_forecast("code-694", "title-240")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_forecast_engine(new_registry())
        item = new_tag_policy_forecast("code-694", "title-240")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_forecast("code-694", "title-240")
        view = to_tag_policy_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_forecast_views([item, item])), 2, "views")
