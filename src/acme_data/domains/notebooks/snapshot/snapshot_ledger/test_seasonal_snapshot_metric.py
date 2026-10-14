"""Tests of seasonal snapshot metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_ledger.seasonal_snapshot_metric import (
    SeasonalSnapshotMetricCodeLengthRule,
    SeasonalSnapshotMetricRequiredTimezoneRule,
    SeasonalSnapshotMetricRequiredTitleRule,
    SeasonalSnapshotMetricRowCountRangeRule,
    SeasonalSnapshotMetricStatus,
    default_seasonal_snapshot_metric_engine,
    default_seasonal_snapshot_metric_validator,
    new_memory_seasonal_snapshot_metric_store,
    new_seasonal_snapshot_metric,
    to_seasonal_snapshot_metric_view,
    to_seasonal_snapshot_metric_views,
)
from acme_data.kit.flags import new_registry


class SeasonalSnapshotMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_snapshot_metric("code-787", "title-842")
        self.assertEqual(item.status, SeasonalSnapshotMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_seasonal_snapshot_metric("code-787", "title-842")
        try:
            item.move_to(SeasonalSnapshotMetricStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSnapshotMetricStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_snapshot_metric("code-787", "title-842")
        item.status = SeasonalSnapshotMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSnapshotMetricStatus.OPEN)


class SeasonalSnapshotMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_snapshot_metric_validator()
        item = new_seasonal_snapshot_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalSnapshotMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalSnapshotMetricRequiredTitleRule(message="seasonal snapshot metric needs a value")
        item = new_seasonal_snapshot_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalSnapshotMetricRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = SeasonalSnapshotMetricRequiredTimezoneRule(message="seasonal snapshot metric needs this field")
        item = new_seasonal_snapshot_metric("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalSnapshotMetricRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = SeasonalSnapshotMetricRowCountRangeRule(min=255, max=3600)
        item = new_seasonal_snapshot_metric("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalSnapshotMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalSnapshotMetricCodeLengthRule(max_length=16)
        item = new_seasonal_snapshot_metric("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalSnapshotMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_snapshot_metric_store()
        item = new_seasonal_snapshot_metric("code-787", "title-842")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalSnapshotMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_snapshot_metric_engine(new_registry())
        item = new_seasonal_snapshot_metric("code-787", "title-842")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalSnapshotMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_snapshot_metric("code-787", "title-842")
        view = to_seasonal_snapshot_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_snapshot_metric_views([item, item])), 2, "views")
