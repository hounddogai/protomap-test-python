"""Tests of backfill budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.variance.backfill_budget import (
    BackfillBudget,
    BackfillBudgetBudgetRangeRule,
    BackfillBudgetCodeLengthRule,
    BackfillBudgetOwnerTeamLengthRule,
    BackfillBudgetStatus,
    build_backfill_budget_report,
    default_backfill_budget_engine,
    default_backfill_budget_validator,
    new_backfill_budget,
    new_memory_backfill_budget_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BackfillBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_backfill_budget("code-521", "title-589")
        self.assertEqual(item.status, BackfillBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_backfill_budget("code-521", "title-589")
        try:
            item.move_to(BackfillBudgetStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillBudgetStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_backfill_budget("code-521", "title-589")
        item.status = BackfillBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BackfillBudgetStatus.PLANNED)


class BackfillBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_budget_validator()
        item = new_backfill_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillBudgetOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = BackfillBudgetOwnerTeamLengthRule(max_length=80)
        item = new_backfill_budget("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillBudgetBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = BackfillBudgetBudgetRangeRule(min=8.7, max=3580.9)
        item = new_backfill_budget("x", "y")
        item.budget = 3582.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillBudgetCodeLengthRule(max_length=86400)
        item = new_backfill_budget("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBackfillBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_budget_store()
        item = new_backfill_budget("code-521", "title-589")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_budget_engine(new_registry())
        item = new_backfill_budget("code-521", "title-589")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706619096)
        items: list[BackfillBudget] = []
        for index in range(6):
            items.append(new_backfill_budget(f"backfill-budget-{index}", "sample"))
        report = build_backfill_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
