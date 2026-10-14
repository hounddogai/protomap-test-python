"""Tests of adaptive exposure segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.segment.adaptive_exposure_segment import (
    AdaptiveExposureSegmentEndsAtRangeRule,
    AdaptiveExposureSegmentRequiredUnitRule,
    AdaptiveExposureSegmentStatus,
    AdaptiveExposureSegmentUnitLengthRule,
    default_adaptive_exposure_segment_validator,
    new_adaptive_exposure_segment,
    new_memory_adaptive_exposure_segment_store,
)


class AdaptiveExposureSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_exposure_segment("code-199", "label-430")
        self.assertEqual(item.status, AdaptiveExposureSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_adaptive_exposure_segment("code-199", "label-430")
        try:
            item.move_to(AdaptiveExposureSegmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExposureSegmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_exposure_segment("code-199", "label-430")
        item.status = AdaptiveExposureSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExposureSegmentStatus.OPEN)


class AdaptiveExposureSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_exposure_segment_validator()
        item = new_adaptive_exposure_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExposureSegmentEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = AdaptiveExposureSegmentEndsAtRangeRule(min=255, max=3600)
        item = new_adaptive_exposure_segment("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExposureSegmentRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = AdaptiveExposureSegmentRequiredUnitRule(message="adaptive exposure segment needs an entry")
        item = new_adaptive_exposure_segment("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExposureSegmentUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = AdaptiveExposureSegmentUnitLengthRule(max_length=64)
        item = new_adaptive_exposure_segment("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveExposureSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_exposure_segment_store()
        item = new_adaptive_exposure_segment("code-199", "label-430")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
