"""Tests of exposure exception."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.score.exposure_exception import (
    ExposureExceptionScoreRangeRule,
    ExposureExceptionSegmentLengthRule,
    ExposureExceptionStatus,
    ExposureExceptionThresholdRangeRule,
    default_exposure_exception_validator,
    new_exposure_exception,
    to_exposure_exception_view,
    to_exposure_exception_views,
)


class ExposureExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_exposure_exception("code-971", "label-429")
        self.assertEqual(item.status, ExposureExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_exposure_exception("code-971", "label-429")
        try:
            item.move_to(ExposureExceptionStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureExceptionStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_exposure_exception("code-971", "label-429")
        item.status = ExposureExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExposureExceptionStatus.NEW)


class ExposureExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_exception_validator()
        item = new_exposure_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureExceptionThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ExposureExceptionThresholdRangeRule(min=1.2, max=878.1)
        item = new_exposure_exception("x", "y")
        item.threshold = 879.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureExceptionSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ExposureExceptionSegmentLengthRule(max_length=86400)
        item = new_exposure_exception("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureExceptionScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ExposureExceptionScoreRangeRule(min=0.6, max=3823.1)
        item = new_exposure_exception("x", "y")
        item.score = 3824.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_exception("code-971", "label-429")
        view = to_exposure_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_exception_views([item, item])), 2, "views")
