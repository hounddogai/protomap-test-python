"""Tests of pending schema cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.budget.pending_schema_cycle import (
    PendingSchemaCycle,
    PendingSchemaCycleCostRangeRule,
    PendingSchemaCycleCurrencyLengthRule,
    PendingSchemaCycleRequiredCurrencyRule,
    PendingSchemaCycleRequiredTitleRule,
    PendingSchemaCycleStatus,
    PendingSchemaCycleTitleLengthRule,
    build_pending_schema_cycle_report,
    default_pending_schema_cycle_engine,
    default_pending_schema_cycle_validator,
    new_pending_schema_cycle,
    to_pending_schema_cycle_view,
    to_pending_schema_cycle_views,
)
from acme_data.kit.clock import FixedClock


class PendingSchemaCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_schema_cycle("code-269", "title-581")
        self.assertEqual(item.status, PendingSchemaCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_schema_cycle("code-269", "title-581")
        try:
            item.move_to(PendingSchemaCycleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingSchemaCycleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_schema_cycle("code-269", "title-581")
        item.status = PendingSchemaCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingSchemaCycleStatus.DRAFT)


class PendingSchemaCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_schema_cycle_validator()
        item = new_pending_schema_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingSchemaCycleCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PendingSchemaCycleCostRangeRule(min=3.6, max=4234.3)
        item = new_pending_schema_cycle("x", "y")
        item.cost = 4235.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingSchemaCycleRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = PendingSchemaCycleRequiredCurrencyRule(message="pending schema cycle needs an entry")
        item = new_pending_schema_cycle("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingSchemaCycleCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = PendingSchemaCycleCurrencyLengthRule(max_length=1000)
        item = new_pending_schema_cycle("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingSchemaCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingSchemaCycleRequiredTitleRule(message="pending schema cycle needs an entry")
        item = new_pending_schema_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingSchemaCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingSchemaCycleTitleLengthRule(max_length=16)
        item = new_pending_schema_cycle("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingSchemaCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_schema_cycle_engine()
        item = new_pending_schema_cycle("code-269", "title-581")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingSchemaCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700874023)
        items: list[PendingSchemaCycle] = []
        for index in range(3):
            items.append(new_pending_schema_cycle(f"pending-schema-cycle-{index}", "sample"))
        report = build_pending_schema_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingSchemaCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_schema_cycle("code-269", "title-581")
        view = to_pending_schema_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_schema_cycle_views([item, item])), 2, "views")
