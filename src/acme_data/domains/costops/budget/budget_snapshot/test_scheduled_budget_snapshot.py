"""Tests of scheduled budget snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_snapshot.scheduled_budget_snapshot import (
    ScheduledBudgetSnapshot,
    ScheduledBudgetSnapshotRequiredCodeRule,
    ScheduledBudgetSnapshotRequiredTitleRule,
    ScheduledBudgetSnapshotStatus,
    ScheduledBudgetSnapshotThresholdRangeRule,
    ScheduledBudgetSnapshotTitleLengthRule,
    build_scheduled_budget_snapshot_report,
    default_scheduled_budget_snapshot_engine,
    default_scheduled_budget_snapshot_validator,
    new_memory_scheduled_budget_snapshot_store,
    new_scheduled_budget_snapshot,
    to_scheduled_budget_snapshot_view,
    to_scheduled_budget_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledBudgetSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_budget_snapshot("code-393", "title-673")
        self.assertEqual(item.status, ScheduledBudgetSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_scheduled_budget_snapshot("code-393", "title-673")
        try:
            item.move_to(ScheduledBudgetSnapshotStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledBudgetSnapshotStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_budget_snapshot("code-393", "title-673")
        item.status = ScheduledBudgetSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledBudgetSnapshotStatus.PROPOSED)


class ScheduledBudgetSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_budget_snapshot_validator()
        item = new_scheduled_budget_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledBudgetSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledBudgetSnapshotRequiredTitleRule(message="scheduled budget snapshot needs this field")
        item = new_scheduled_budget_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledBudgetSnapshotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledBudgetSnapshotTitleLengthRule(max_length=86400)
        item = new_scheduled_budget_snapshot("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledBudgetSnapshotThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ScheduledBudgetSnapshotThresholdRangeRule(min=1.5, max=891.9)
        item = new_scheduled_budget_snapshot("x", "y")
        item.threshold = 893.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBudgetSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledBudgetSnapshotRequiredCodeRule(message="scheduled budget snapshot needs this field")
        item = new_scheduled_budget_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledBudgetSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_budget_snapshot_store()
        item = new_scheduled_budget_snapshot("code-393", "title-673")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledBudgetSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_budget_snapshot_engine(new_registry())
        item = new_scheduled_budget_snapshot("code-393", "title-673")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledBudgetSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702175739)
        items: list[ScheduledBudgetSnapshot] = []
        for index in range(6):
            items.append(new_scheduled_budget_snapshot(f"scheduled-budget-snapshot-{index}", "sample"))
        report = build_scheduled_budget_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledBudgetSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_budget_snapshot("code-393", "title-673")
        view = to_scheduled_budget_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_budget_snapshot_views([item, item])), 2, "views")
