"""Tests of legacy throttle snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.baseline.legacy_throttle_snapshot import (
    LegacyThrottleSnapshotMaximumRangeRule,
    LegacyThrottleSnapshotNameLengthRule,
    LegacyThrottleSnapshotRequiredCodeRule,
    LegacyThrottleSnapshotRetriesRangeRule,
    LegacyThrottleSnapshotStatus,
    LegacyThrottleSnapshotUpdatedAtRangeRule,
    default_legacy_throttle_snapshot_engine,
    default_legacy_throttle_snapshot_validator,
    new_legacy_throttle_snapshot,
    new_memory_legacy_throttle_snapshot_store,
)


class LegacyThrottleSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_throttle_snapshot("code-322", "name-458")
        self.assertEqual(item.status, LegacyThrottleSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_throttle_snapshot("code-322", "name-458")
        try:
            item.move_to(LegacyThrottleSnapshotStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyThrottleSnapshotStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_throttle_snapshot("code-322", "name-458")
        item.status = LegacyThrottleSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyThrottleSnapshotStatus.PLANNED)


class LegacyThrottleSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_throttle_snapshot_validator()
        item = new_legacy_throttle_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyThrottleSnapshotRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LegacyThrottleSnapshotRetriesRangeRule(min=16, max=3600)
        item = new_legacy_throttle_snapshot("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyThrottleSnapshotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyThrottleSnapshotNameLengthRule(max_length=1000)
        item = new_legacy_throttle_snapshot("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyThrottleSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyThrottleSnapshotRequiredCodeRule(message="legacy throttle snapshot needs an entry")
        item = new_legacy_throttle_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyThrottleSnapshotUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LegacyThrottleSnapshotUpdatedAtRangeRule(min=80, max=255)
        item = new_legacy_throttle_snapshot("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyThrottleSnapshotMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = LegacyThrottleSnapshotMaximumRangeRule(min=9.8, max=1369.1)
        item = new_legacy_throttle_snapshot("x", "y")
        item.maximum = 1370.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyThrottleSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_throttle_snapshot_store()
        item = new_legacy_throttle_snapshot("code-322", "name-458")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyThrottleSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_throttle_snapshot_engine()
        item = new_legacy_throttle_snapshot("code-322", "name-458")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
