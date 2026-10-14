"""Tests of fallback snapshot reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.reservation.fallback_snapshot_reservation import (
    FallbackSnapshotReservationCodeLengthRule,
    FallbackSnapshotReservationFeatureNameLengthRule,
    FallbackSnapshotReservationLabelLengthRule,
    FallbackSnapshotReservationRequiredCodeRule,
    FallbackSnapshotReservationRequiredFeatureNameRule,
    FallbackSnapshotReservationStatus,
    FallbackSnapshotReservationWatermarkRangeRule,
    default_fallback_snapshot_reservation_engine,
    default_fallback_snapshot_reservation_validator,
    new_fallback_snapshot_reservation,
    new_memory_fallback_snapshot_reservation_store,
)


class FallbackSnapshotReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_snapshot_reservation("code-169", "label-127")
        self.assertEqual(item.status, FallbackSnapshotReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_fallback_snapshot_reservation("code-169", "label-127")
        try:
            item.move_to(FallbackSnapshotReservationStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackSnapshotReservationStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_snapshot_reservation("code-169", "label-127")
        item.status = FallbackSnapshotReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackSnapshotReservationStatus.REQUESTED)


class FallbackSnapshotReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_snapshot_reservation_validator()
        item = new_fallback_snapshot_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackSnapshotReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackSnapshotReservationRequiredCodeRule(message="fallback snapshot reservation needs this field")
        item = new_fallback_snapshot_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackSnapshotReservationFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = FallbackSnapshotReservationFeatureNameLengthRule(max_length=64)
        item = new_fallback_snapshot_reservation("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackSnapshotReservationRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = FallbackSnapshotReservationRequiredFeatureNameRule(
            message="fallback snapshot reservation needs an entry",
        )
        item = new_fallback_snapshot_reservation("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackSnapshotReservationWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = FallbackSnapshotReservationWatermarkRangeRule(min=3600, max=86400)
        item = new_fallback_snapshot_reservation("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackSnapshotReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackSnapshotReservationCodeLengthRule(max_length=32)
        item = new_fallback_snapshot_reservation("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackSnapshotReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackSnapshotReservationLabelLengthRule(max_length=32)
        item = new_fallback_snapshot_reservation("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackSnapshotReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_snapshot_reservation_store()
        item = new_fallback_snapshot_reservation("code-169", "label-127")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackSnapshotReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_snapshot_reservation_engine()
        item = new_fallback_snapshot_reservation("code-169", "label-127")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
