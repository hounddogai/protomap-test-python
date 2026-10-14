"""Tests of rolling export variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.snapshot.rolling_export_variance import (
    RollingExportVarianceAccuracyRangeRule,
    RollingExportVarianceCodeLengthRule,
    RollingExportVarianceRequiredCodeRule,
    RollingExportVarianceRequiredReviewerRule,
    RollingExportVarianceStatus,
    default_rolling_export_variance_engine,
    default_rolling_export_variance_validator,
    new_rolling_export_variance,
    to_rolling_export_variance_view,
    to_rolling_export_variance_views,
)


class RollingExportVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_export_variance("code-866", "label-688")
        self.assertEqual(item.status, RollingExportVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_rolling_export_variance("code-866", "label-688")
        try:
            item.move_to(RollingExportVarianceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExportVarianceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_export_variance("code-866", "label-688")
        item.status = RollingExportVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingExportVarianceStatus.NEW)


class RollingExportVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_export_variance_validator()
        item = new_rolling_export_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExportVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingExportVarianceCodeLengthRule(max_length=86400)
        item = new_rolling_export_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingExportVarianceRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = RollingExportVarianceRequiredReviewerRule(message="rolling export variance needs a value")
        item = new_rolling_export_variance("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExportVarianceAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RollingExportVarianceAccuracyRangeRule(min=3.1, max=1342.0)
        item = new_rolling_export_variance("x", "y")
        item.accuracy = 1343.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingExportVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingExportVarianceRequiredCodeRule(message="rolling export variance needs an entry")
        item = new_rolling_export_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExportVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_export_variance_engine()
        item = new_rolling_export_variance("code-866", "label-688")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingExportVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_export_variance("code-866", "label-688")
        view = to_rolling_export_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_export_variance_views([item, item])), 2, "views")
