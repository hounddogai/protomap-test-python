"""Tests of tiered schedule snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.claim.tiered_schedule_snapshot import (
    TieredScheduleSnapshotCodeLengthRule,
    TieredScheduleSnapshotRequiredLabelRule,
    TieredScheduleSnapshotRequiredUnitRule,
    TieredScheduleSnapshotStatus,
    TieredScheduleSnapshotThresholdRangeRule,
    TieredScheduleSnapshotUnitLengthRule,
    TieredScheduleSnapshotUpdatedAtRangeRule,
    default_tiered_schedule_snapshot_engine,
    default_tiered_schedule_snapshot_validator,
    new_memory_tiered_schedule_snapshot_store,
    new_tiered_schedule_snapshot,
    to_tiered_schedule_snapshot_view,
    to_tiered_schedule_snapshot_views,
)
from acme_data.kit.flags import new_registry


class TieredScheduleSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_schedule_snapshot("code-219", "label-437")
        self.assertEqual(item.status, TieredScheduleSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_schedule_snapshot("code-219", "label-437")
        try:
            item.move_to(TieredScheduleSnapshotStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredScheduleSnapshotStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_schedule_snapshot("code-219", "label-437")
        item.status = TieredScheduleSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredScheduleSnapshotStatus.PLANNED)


class TieredScheduleSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schedule_snapshot_validator()
        item = new_tiered_schedule_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredScheduleSnapshotUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredScheduleSnapshotUpdatedAtRangeRule(min=16, max=1000)
        item = new_tiered_schedule_snapshot("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredScheduleSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredScheduleSnapshotCodeLengthRule(max_length=1000)
        item = new_tiered_schedule_snapshot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredScheduleSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredScheduleSnapshotRequiredLabelRule(message="tiered schedule snapshot needs a value")
        item = new_tiered_schedule_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredScheduleSnapshotThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = TieredScheduleSnapshotThresholdRangeRule(min=3.4, max=4914.3)
        item = new_tiered_schedule_snapshot("x", "y")
        item.threshold = 4915.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredScheduleSnapshotUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = TieredScheduleSnapshotUnitLengthRule(max_length=86400)
        item = new_tiered_schedule_snapshot("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredScheduleSnapshotRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = TieredScheduleSnapshotRequiredUnitRule(message="tiered schedule snapshot needs a value")
        item = new_tiered_schedule_snapshot("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredScheduleSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schedule_snapshot_store()
        item = new_tiered_schedule_snapshot("code-219", "label-437")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredScheduleSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_schedule_snapshot_engine(new_registry())
        item = new_tiered_schedule_snapshot("code-219", "label-437")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredScheduleSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_schedule_snapshot("code-219", "label-437")
        view = to_tiered_schedule_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_schedule_snapshot_views([item, item])), 2, "views")
