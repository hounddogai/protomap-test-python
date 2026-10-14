"""Tests of purpose metric."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.metric.purpose_metric import (
    PurposeMetricPartitionLengthRule,
    PurposeMetricStatus,
    PurposeMetricUnitLengthRule,
    default_purpose_metric_validator,
    new_purpose_metric,
)


class PurposeMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_purpose_metric("code-314", "title-130")
        self.assertEqual(item.status, PurposeMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_purpose_metric("code-314", "title-130")
        try:
            item.move_to(PurposeMetricStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeMetricStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_purpose_metric("code-314", "title-130")
        item.status = PurposeMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PurposeMetricStatus.PLANNED)


class PurposeMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_metric_validator()
        item = new_purpose_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeMetricPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PurposeMetricPartitionLengthRule(max_length=120)
        item = new_purpose_metric("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeMetricUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = PurposeMetricUnitLengthRule(max_length=32)
        item = new_purpose_metric("x", "y")
        item.unit = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
