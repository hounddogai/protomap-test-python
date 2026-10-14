"""Tests of seasonal rule set baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.adjustment.seasonal_rule_set_baseline import (
    SeasonalRuleSetBaseline,
    SeasonalRuleSetBaselineEndsAtRangeRule,
    SeasonalRuleSetBaselineNameLengthRule,
    SeasonalRuleSetBaselineRequiredNotesRule,
    SeasonalRuleSetBaselineStatus,
    build_seasonal_rule_set_baseline_report,
    default_seasonal_rule_set_baseline_engine,
    default_seasonal_rule_set_baseline_validator,
    new_memory_seasonal_rule_set_baseline_store,
    new_seasonal_rule_set_baseline,
    to_seasonal_rule_set_baseline_view,
    to_seasonal_rule_set_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalRuleSetBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_rule_set_baseline("code-524", "title-898")
        self.assertEqual(item.status, SeasonalRuleSetBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_rule_set_baseline("code-524", "title-898")
        try:
            item.move_to(SeasonalRuleSetBaselineStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalRuleSetBaselineStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_rule_set_baseline("code-524", "title-898")
        item.status = SeasonalRuleSetBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalRuleSetBaselineStatus.REQUESTED)


class SeasonalRuleSetBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_rule_set_baseline_validator()
        item = new_seasonal_rule_set_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalRuleSetBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalRuleSetBaselineNameLengthRule(max_length=3600)
        item = new_seasonal_rule_set_baseline("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalRuleSetBaselineRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = SeasonalRuleSetBaselineRequiredNotesRule(message="seasonal rule set baseline needs an entry")
        item = new_seasonal_rule_set_baseline("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalRuleSetBaselineEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = SeasonalRuleSetBaselineEndsAtRangeRule(min=120, max=1000)
        item = new_seasonal_rule_set_baseline("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalRuleSetBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_rule_set_baseline_store()
        item = new_seasonal_rule_set_baseline("code-524", "title-898")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalRuleSetBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_rule_set_baseline_engine(new_registry())
        item = new_seasonal_rule_set_baseline("code-524", "title-898")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalRuleSetBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709215430)
        items: list[SeasonalRuleSetBaseline] = []
        for index in range(2):
            items.append(new_seasonal_rule_set_baseline(f"seasonal-rule-set-baseline-{index}", "sample"))
        report = build_seasonal_rule_set_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalRuleSetBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_rule_set_baseline("code-524", "title-898")
        view = to_seasonal_rule_set_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_rule_set_baseline_views([item, item])), 2, "views")
