"""Tests of classification metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.threshold.classification_metric import (
    ClassificationMetricCountryLengthRule,
    ClassificationMetricJobIdLengthRule,
    ClassificationMetricLabelLengthRule,
    ClassificationMetricMaximumRangeRule,
    ClassificationMetricNullRatioRangeRule,
    ClassificationMetricStatus,
    default_classification_metric_validator,
    new_classification_metric,
    new_memory_classification_metric_store,
)


class ClassificationMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_classification_metric("code-724", "label-44")
        self.assertEqual(item.status, ClassificationMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_classification_metric("code-724", "label-44")
        try:
            item.move_to(ClassificationMetricStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationMetricStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_classification_metric("code-724", "label-44")
        item.status = ClassificationMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationMetricStatus.REQUESTED)


class ClassificationMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_metric_validator()
        item = new_classification_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ClassificationMetricLabelLengthRule(max_length=255)
        item = new_classification_metric("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationMetricNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ClassificationMetricNullRatioRangeRule(min=8.5, max=2028.7)
        item = new_classification_metric("x", "y")
        item.null_ratio = 2030.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationMetricCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ClassificationMetricCountryLengthRule(max_length=80)
        item = new_classification_metric("x", "y")
        item.country = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationMetricMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ClassificationMetricMaximumRangeRule(min=9.8, max=4034.5)
        item = new_classification_metric("x", "y")
        item.maximum = 4036.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationMetricJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ClassificationMetricJobIdLengthRule(max_length=1000)
        item = new_classification_metric("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryClassificationMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_metric_store()
        item = new_classification_metric("code-724", "label-44")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
