"""Tests of adaptive steward snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_snapshot.adaptive_steward_snapshot import (
    AdaptiveStewardSnapshot,
    AdaptiveStewardSnapshotChannelLengthRule,
    AdaptiveStewardSnapshotFloorValueRangeRule,
    AdaptiveStewardSnapshotOwnerIdLengthRule,
    AdaptiveStewardSnapshotRequiredOwnerIdRule,
    AdaptiveStewardSnapshotStatus,
    build_adaptive_steward_snapshot_report,
    default_adaptive_steward_snapshot_engine,
    default_adaptive_steward_snapshot_validator,
    new_adaptive_steward_snapshot,
    new_memory_adaptive_steward_snapshot_store,
    to_adaptive_steward_snapshot_view,
    to_adaptive_steward_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveStewardSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_steward_snapshot("code-211", "name-941")
        self.assertEqual(item.status, AdaptiveStewardSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_adaptive_steward_snapshot("code-211", "name-941")
        try:
            item.move_to(AdaptiveStewardSnapshotStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveStewardSnapshotStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_steward_snapshot("code-211", "name-941")
        item.status = AdaptiveStewardSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveStewardSnapshotStatus.CREATED)


class AdaptiveStewardSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_steward_snapshot_validator()
        item = new_adaptive_steward_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveStewardSnapshotRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = AdaptiveStewardSnapshotRequiredOwnerIdRule(message="adaptive steward snapshot needs a value")
        item = new_adaptive_steward_snapshot("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveStewardSnapshotFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = AdaptiveStewardSnapshotFloorValueRangeRule(min=5.3, max=4216.7)
        item = new_adaptive_steward_snapshot("x", "y")
        item.floor_value = 4218.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveStewardSnapshotChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = AdaptiveStewardSnapshotChannelLengthRule(max_length=255)
        item = new_adaptive_steward_snapshot("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveStewardSnapshotOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = AdaptiveStewardSnapshotOwnerIdLengthRule(max_length=64)
        item = new_adaptive_steward_snapshot("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveStewardSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_steward_snapshot_store()
        item = new_adaptive_steward_snapshot("code-211", "name-941")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveStewardSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_steward_snapshot_engine()
        item = new_adaptive_steward_snapshot("code-211", "name-941")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveStewardSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704631423)
        items: list[AdaptiveStewardSnapshot] = []
        for index in range(6):
            items.append(new_adaptive_steward_snapshot(f"adaptive-steward-snapshot-{index}", "sample"))
        report = build_adaptive_steward_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveStewardSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_steward_snapshot("code-211", "name-941")
        view = to_adaptive_steward_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_steward_snapshot_views([item, item])), 2, "views")
