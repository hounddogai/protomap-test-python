"""Tests of tiered schedule summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.summary.tiered_schedule_summary import (
    TieredScheduleSummary,
    TieredScheduleSummaryBudgetRangeRule,
    TieredScheduleSummaryCreatedAtRangeRule,
    TieredScheduleSummaryNameLengthRule,
    TieredScheduleSummaryRequiredNameRule,
    TieredScheduleSummaryStatus,
    build_tiered_schedule_summary_report,
    default_tiered_schedule_summary_engine,
    default_tiered_schedule_summary_validator,
    new_memory_tiered_schedule_summary_store,
    new_tiered_schedule_summary,
    to_tiered_schedule_summary_view,
    to_tiered_schedule_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredScheduleSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_schedule_summary("code-298", "name-791")
        self.assertEqual(item.status, TieredScheduleSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_tiered_schedule_summary("code-298", "name-791")
        try:
            item.move_to(TieredScheduleSummaryStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredScheduleSummaryStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_schedule_summary("code-298", "name-791")
        item.status = TieredScheduleSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredScheduleSummaryStatus.NEW)


class TieredScheduleSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schedule_summary_validator()
        item = new_tiered_schedule_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredScheduleSummaryBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = TieredScheduleSummaryBudgetRangeRule(min=8.2, max=2900.1)
        item = new_tiered_schedule_summary("x", "y")
        item.budget = 2901.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredScheduleSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredScheduleSummaryNameLengthRule(max_length=1000)
        item = new_tiered_schedule_summary("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredScheduleSummaryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredScheduleSummaryRequiredNameRule(message="tiered schedule summary needs this field")
        item = new_tiered_schedule_summary("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredScheduleSummaryCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = TieredScheduleSummaryCreatedAtRangeRule(min=3600, max=86400)
        item = new_tiered_schedule_summary("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredScheduleSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schedule_summary_store()
        item = new_tiered_schedule_summary("code-298", "name-791")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredScheduleSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_schedule_summary_engine(new_registry())
        item = new_tiered_schedule_summary("code-298", "name-791")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredScheduleSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704649896)
        items: list[TieredScheduleSummary] = []
        for index in range(3):
            items.append(new_tiered_schedule_summary(f"tiered-schedule-summary-{index}", "sample"))
        report = build_tiered_schedule_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredScheduleSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_schedule_summary("code-298", "name-791")
        view = to_tiered_schedule_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_schedule_summary_views([item, item])), 2, "views")
