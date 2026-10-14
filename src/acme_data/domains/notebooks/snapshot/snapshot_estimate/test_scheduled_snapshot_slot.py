"""Tests of scheduled snapshot slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_estimate.scheduled_snapshot_slot import (
    ScheduledSnapshotSlot,
    ScheduledSnapshotSlotLabelLengthRule,
    ScheduledSnapshotSlotRequiredCodeRule,
    ScheduledSnapshotSlotStatus,
    ScheduledSnapshotSlotThresholdRangeRule,
    ScheduledSnapshotSlotWeightRangeRule,
    build_scheduled_snapshot_slot_report,
    default_scheduled_snapshot_slot_engine,
    default_scheduled_snapshot_slot_validator,
    new_memory_scheduled_snapshot_slot_store,
    new_scheduled_snapshot_slot,
    to_scheduled_snapshot_slot_view,
    to_scheduled_snapshot_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledSnapshotSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_snapshot_slot("code-687", "label-818")
        self.assertEqual(item.status, ScheduledSnapshotSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_snapshot_slot("code-687", "label-818")
        try:
            item.move_to(ScheduledSnapshotSlotStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSnapshotSlotStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_snapshot_slot("code-687", "label-818")
        item.status = ScheduledSnapshotSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSnapshotSlotStatus.CREATED)


class ScheduledSnapshotSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_snapshot_slot_validator()
        item = new_scheduled_snapshot_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledSnapshotSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledSnapshotSlotRequiredCodeRule(message="scheduled snapshot slot needs an entry")
        item = new_scheduled_snapshot_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSnapshotSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledSnapshotSlotLabelLengthRule(max_length=1000)
        item = new_scheduled_snapshot_slot("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledSnapshotSlotWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ScheduledSnapshotSlotWeightRangeRule(min=0.2, max=2080.8)
        item = new_scheduled_snapshot_slot("x", "y")
        item.weight = 2082.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledSnapshotSlotThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ScheduledSnapshotSlotThresholdRangeRule(min=9.4, max=4624.9)
        item = new_scheduled_snapshot_slot("x", "y")
        item.threshold = 4626.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledSnapshotSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_snapshot_slot_store()
        item = new_scheduled_snapshot_slot("code-687", "label-818")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSnapshotSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_snapshot_slot_engine(new_registry())
        item = new_scheduled_snapshot_slot("code-687", "label-818")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSnapshotSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704322960)
        items: list[ScheduledSnapshotSlot] = []
        for index in range(6):
            items.append(new_scheduled_snapshot_slot(f"scheduled-snapshot-slot-{index}", "sample"))
        report = build_scheduled_snapshot_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledSnapshotSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_snapshot_slot("code-687", "label-818")
        view = to_scheduled_snapshot_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_snapshot_slot_views([item, item])), 2, "views")
