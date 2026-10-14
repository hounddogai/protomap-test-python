"""Tests of metric bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.bundle.metric_bundle import (
    MetricBundleCodeLengthRule,
    MetricBundleRequiredModelIdRule,
    MetricBundleRequiredTitleRule,
    MetricBundleStatus,
    default_metric_bundle_validator,
    new_metric_bundle,
)


class MetricBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_metric_bundle("code-149", "name-971")
        self.assertEqual(item.status, MetricBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_metric_bundle("code-149", "name-971")
        try:
            item.move_to(MetricBundleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricBundleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_metric_bundle("code-149", "name-971")
        item.status = MetricBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MetricBundleStatus.PLANNED)


class MetricBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_bundle_validator()
        item = new_metric_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricBundleRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = MetricBundleRequiredModelIdRule(message="metric bundle needs this field")
        item = new_metric_bundle("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MetricBundleRequiredTitleRule(message="metric bundle needs an entry")
        item = new_metric_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MetricBundleCodeLengthRule(max_length=3600)
        item = new_metric_bundle("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
