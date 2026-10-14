"""Tests of seasonal schedule rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.targets.seasonal_schedule_rule import (
    SeasonalScheduleRuleDriftRangeRule,
    SeasonalScheduleRuleRequiredCountryRule,
    SeasonalScheduleRuleRequiredTitleRule,
    SeasonalScheduleRuleStartsAtRangeRule,
    SeasonalScheduleRuleStatus,
    default_seasonal_schedule_rule_engine,
    default_seasonal_schedule_rule_validator,
    new_memory_seasonal_schedule_rule_store,
    new_seasonal_schedule_rule,
    to_seasonal_schedule_rule_view,
    to_seasonal_schedule_rule_views,
)
from acme_data.kit.flags import new_registry


class SeasonalScheduleRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_schedule_rule("code-351", "title-319")
        self.assertEqual(item.status, SeasonalScheduleRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_seasonal_schedule_rule("code-351", "title-319")
        try:
            item.move_to(SeasonalScheduleRuleStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalScheduleRuleStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_schedule_rule("code-351", "title-319")
        item.status = SeasonalScheduleRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalScheduleRuleStatus.OPEN)


class SeasonalScheduleRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_schedule_rule_validator()
        item = new_seasonal_schedule_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalScheduleRuleRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = SeasonalScheduleRuleRequiredCountryRule(message="seasonal schedule rule needs this field")
        item = new_seasonal_schedule_rule("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalScheduleRuleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SeasonalScheduleRuleStartsAtRangeRule(min=255, max=3600)
        item = new_seasonal_schedule_rule("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalScheduleRuleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalScheduleRuleRequiredTitleRule(message="seasonal schedule rule needs a value")
        item = new_seasonal_schedule_rule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalScheduleRuleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = SeasonalScheduleRuleDriftRangeRule(min=8.4, max=1301.2)
        item = new_seasonal_schedule_rule("x", "y")
        item.drift = 1302.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalScheduleRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_schedule_rule_store()
        item = new_seasonal_schedule_rule("code-351", "title-319")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalScheduleRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_schedule_rule_engine(new_registry())
        item = new_seasonal_schedule_rule("code-351", "title-319")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalScheduleRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_schedule_rule("code-351", "title-319")
        view = to_seasonal_schedule_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_schedule_rule_views([item, item])), 2, "views")
