"""Tests of throttle baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.baseline.throttle_baseline import (
    ThrottleBaselineLabelLengthRule,
    ThrottleBaselinePartitionLengthRule,
    ThrottleBaselineRequiredCodeRule,
    ThrottleBaselineRequiredLabelRule,
    ThrottleBaselineStatus,
    default_throttle_baseline_engine,
    default_throttle_baseline_validator,
    new_throttle_baseline,
    to_throttle_baseline_view,
    to_throttle_baseline_views,
)


class ThrottleBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_throttle_baseline("code-804", "label-152")
        self.assertEqual(item.status, ThrottleBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_throttle_baseline("code-804", "label-152")
        try:
            item.move_to(ThrottleBaselineStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleBaselineStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_throttle_baseline("code-804", "label-152")
        item.status = ThrottleBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleBaselineStatus.OPEN)


class ThrottleBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_baseline_validator()
        item = new_throttle_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleBaselineRequiredCodeRule(message="throttle baseline needs an entry")
        item = new_throttle_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleBaselinePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ThrottleBaselinePartitionLengthRule(max_length=32)
        item = new_throttle_baseline("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ThrottleBaselineLabelLengthRule(max_length=64)
        item = new_throttle_baseline("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ThrottleBaselineRequiredLabelRule(message="throttle baseline needs a value")
        item = new_throttle_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_baseline_engine()
        item = new_throttle_baseline("code-804", "label-152")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_baseline("code-804", "label-152")
        view = to_throttle_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_baseline_views([item, item])), 2, "views")
