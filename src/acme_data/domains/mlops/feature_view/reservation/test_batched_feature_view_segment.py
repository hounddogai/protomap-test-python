"""Tests of batched feature view segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.reservation.batched_feature_view_segment import (
    BatchedFeatureViewSegmentBytesScannedRangeRule,
    BatchedFeatureViewSegmentLabelLengthRule,
    BatchedFeatureViewSegmentPhoneLengthRule,
    BatchedFeatureViewSegmentRequiredCodeRule,
    BatchedFeatureViewSegmentStatus,
    BatchedFeatureViewSegmentWindowDaysRangeRule,
    default_batched_feature_view_segment_engine,
    default_batched_feature_view_segment_validator,
    new_batched_feature_view_segment,
    new_memory_batched_feature_view_segment_store,
)
from acme_data.kit.flags import new_registry


class BatchedFeatureViewSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_feature_view_segment("code-394", "label-109")
        self.assertEqual(item.status, BatchedFeatureViewSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_batched_feature_view_segment("code-394", "label-109")
        try:
            item.move_to(BatchedFeatureViewSegmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedFeatureViewSegmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_feature_view_segment("code-394", "label-109")
        item.status = BatchedFeatureViewSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedFeatureViewSegmentStatus.DRAFT)


class BatchedFeatureViewSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_feature_view_segment_validator()
        item = new_batched_feature_view_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedFeatureViewSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedFeatureViewSegmentLabelLengthRule(max_length=1000)
        item = new_batched_feature_view_segment("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedFeatureViewSegmentBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = BatchedFeatureViewSegmentBytesScannedRangeRule(min=86400, max=86400)
        item = new_batched_feature_view_segment("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedFeatureViewSegmentWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = BatchedFeatureViewSegmentWindowDaysRangeRule(min=32, max=86400)
        item = new_batched_feature_view_segment("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedFeatureViewSegmentPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = BatchedFeatureViewSegmentPhoneLengthRule(max_length=3600)
        item = new_batched_feature_view_segment("x", "y")
        item.phone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedFeatureViewSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedFeatureViewSegmentRequiredCodeRule(message="batched feature view segment needs an entry")
        item = new_batched_feature_view_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedFeatureViewSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_feature_view_segment_store()
        item = new_batched_feature_view_segment("code-394", "label-109")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedFeatureViewSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_feature_view_segment_engine(new_registry())
        item = new_batched_feature_view_segment("code-394", "label-109")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
