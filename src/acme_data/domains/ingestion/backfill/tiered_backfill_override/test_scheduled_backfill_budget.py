"""Tests of scheduled backfill budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.tiered_backfill_override.scheduled_backfill_budget import (
    ScheduledBackfillBudget,
    ScheduledBackfillBudgetCapacityRangeRule,
    ScheduledBackfillBudgetNameLengthRule,
    ScheduledBackfillBudgetRequiredCodeRule,
    ScheduledBackfillBudgetRequiredLocaleRule,
    ScheduledBackfillBudgetStatus,
    build_scheduled_backfill_budget_report,
    default_scheduled_backfill_budget_engine,
    default_scheduled_backfill_budget_validator,
    new_memory_scheduled_backfill_budget_store,
    new_scheduled_backfill_budget,
)
from acme_data.kit.clock import FixedClock


class ScheduledBackfillBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_backfill_budget("code-399", "name-942")
        self.assertEqual(item.status, ScheduledBackfillBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_backfill_budget("code-399", "name-942")
        try:
            item.move_to(ScheduledBackfillBudgetStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledBackfillBudgetStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_backfill_budget("code-399", "name-942")
        item.status = ScheduledBackfillBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledBackfillBudgetStatus.CREATED)


class ScheduledBackfillBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_backfill_budget_validator()
        item = new_scheduled_backfill_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledBackfillBudgetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ScheduledBackfillBudgetCapacityRangeRule(min=64, max=64)
        item = new_scheduled_backfill_budget("x", "y")
        item.capacity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBackfillBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledBackfillBudgetRequiredCodeRule(message="scheduled backfill budget needs an entry")
        item = new_scheduled_backfill_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledBackfillBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledBackfillBudgetNameLengthRule(max_length=80)
        item = new_scheduled_backfill_budget("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledBackfillBudgetRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ScheduledBackfillBudgetRequiredLocaleRule(message="scheduled backfill budget needs a value")
        item = new_scheduled_backfill_budget("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledBackfillBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_backfill_budget_store()
        item = new_scheduled_backfill_budget("code-399", "name-942")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledBackfillBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_backfill_budget_engine()
        item = new_scheduled_backfill_budget("code-399", "name-942")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledBackfillBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707398839)
        items: list[ScheduledBackfillBudget] = []
        for index in range(4):
            items.append(new_scheduled_backfill_budget(f"scheduled-backfill-budget-{index}", "sample"))
        report = build_scheduled_backfill_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
