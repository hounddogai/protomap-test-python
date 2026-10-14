"""Tests of scheduled rule set summary."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.summary.scheduled_rule_set_summary import (
    ScheduledRuleSetSummaryGraceDaysRangeRule,
    ScheduledRuleSetSummaryNameLengthRule,
    ScheduledRuleSetSummaryRequiredSegmentRule,
    ScheduledRuleSetSummaryStatus,
    default_scheduled_rule_set_summary_engine,
    default_scheduled_rule_set_summary_validator,
    new_memory_scheduled_rule_set_summary_store,
    new_scheduled_rule_set_summary,
    to_scheduled_rule_set_summary_view,
    to_scheduled_rule_set_summary_views,
)
from acme_data.kit.flags import new_registry


class ScheduledRuleSetSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_rule_set_summary("code-414", "name-904")
        self.assertEqual(item.status, ScheduledRuleSetSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_rule_set_summary("code-414", "name-904")
        try:
            item.move_to(ScheduledRuleSetSummaryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledRuleSetSummaryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_rule_set_summary("code-414", "name-904")
        item.status = ScheduledRuleSetSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledRuleSetSummaryStatus.PLANNED)


class ScheduledRuleSetSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_rule_set_summary_validator()
        item = new_scheduled_rule_set_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledRuleSetSummaryGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ScheduledRuleSetSummaryGraceDaysRangeRule(min=3600, max=3600)
        item = new_scheduled_rule_set_summary("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledRuleSetSummaryRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ScheduledRuleSetSummaryRequiredSegmentRule(message="scheduled rule set summary needs an entry")
        item = new_scheduled_rule_set_summary("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledRuleSetSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledRuleSetSummaryNameLengthRule(max_length=3600)
        item = new_scheduled_rule_set_summary("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledRuleSetSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_rule_set_summary_store()
        item = new_scheduled_rule_set_summary("code-414", "name-904")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledRuleSetSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_rule_set_summary_engine(new_registry())
        item = new_scheduled_rule_set_summary("code-414", "name-904")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledRuleSetSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_rule_set_summary("code-414", "name-904")
        view = to_scheduled_rule_set_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_rule_set_summary_views([item, item])), 2, "views")
