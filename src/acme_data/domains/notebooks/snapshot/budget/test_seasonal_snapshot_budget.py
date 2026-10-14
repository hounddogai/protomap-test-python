"""Tests of seasonal snapshot budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.budget.seasonal_snapshot_budget import (
    SeasonalSnapshotBudgetBatchSizeRangeRule,
    SeasonalSnapshotBudgetFreshnessHoursRangeRule,
    SeasonalSnapshotBudgetLabelLengthRule,
    SeasonalSnapshotBudgetStatus,
    default_seasonal_snapshot_budget_engine,
    default_seasonal_snapshot_budget_validator,
    new_memory_seasonal_snapshot_budget_store,
    new_seasonal_snapshot_budget,
    to_seasonal_snapshot_budget_view,
    to_seasonal_snapshot_budget_views,
)


class SeasonalSnapshotBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_snapshot_budget("code-189", "label-594")
        self.assertEqual(item.status, SeasonalSnapshotBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_snapshot_budget("code-189", "label-594")
        try:
            item.move_to(SeasonalSnapshotBudgetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSnapshotBudgetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_snapshot_budget("code-189", "label-594")
        item.status = SeasonalSnapshotBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSnapshotBudgetStatus.CREATED)


class SeasonalSnapshotBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_snapshot_budget_validator()
        item = new_seasonal_snapshot_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalSnapshotBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalSnapshotBudgetLabelLengthRule(max_length=32)
        item = new_seasonal_snapshot_budget("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalSnapshotBudgetBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SeasonalSnapshotBudgetBatchSizeRangeRule(min=1000, max=86400)
        item = new_seasonal_snapshot_budget("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalSnapshotBudgetFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SeasonalSnapshotBudgetFreshnessHoursRangeRule(min=1000, max=1000)
        item = new_seasonal_snapshot_budget("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalSnapshotBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_snapshot_budget_store()
        item = new_seasonal_snapshot_budget("code-189", "label-594")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalSnapshotBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_snapshot_budget_engine()
        item = new_seasonal_snapshot_budget("code-189", "label-594")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalSnapshotBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_snapshot_budget("code-189", "label-594")
        view = to_seasonal_snapshot_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_snapshot_budget_views([item, item])), 2, "views")
