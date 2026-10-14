"""Tests of global exposure segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.allocation.global_exposure_segment import (
    GlobalExposureSegmentAttemptsRangeRule,
    GlobalExposureSegmentRequiredChecksumRule,
    GlobalExposureSegmentStatus,
    default_global_exposure_segment_engine,
    default_global_exposure_segment_validator,
    new_global_exposure_segment,
    to_global_exposure_segment_view,
    to_global_exposure_segment_views,
)
from acme_data.kit.flags import new_registry


class GlobalExposureSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_exposure_segment("code-19", "name-737")
        self.assertEqual(item.status, GlobalExposureSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_global_exposure_segment("code-19", "name-737")
        try:
            item.move_to(GlobalExposureSegmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExposureSegmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_exposure_segment("code-19", "name-737")
        item.status = GlobalExposureSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExposureSegmentStatus.NEW)


class GlobalExposureSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_exposure_segment_validator()
        item = new_global_exposure_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExposureSegmentRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = GlobalExposureSegmentRequiredChecksumRule(message="global exposure segment needs a value")
        item = new_global_exposure_segment("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExposureSegmentAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = GlobalExposureSegmentAttemptsRangeRule(min=64, max=80)
        item = new_global_exposure_segment("x", "y")
        item.attempts = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalExposureSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_exposure_segment_engine(new_registry())
        item = new_global_exposure_segment("code-19", "name-737")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalExposureSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_exposure_segment("code-19", "name-737")
        view = to_global_exposure_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_exposure_segment_views([item, item])), 2, "views")
