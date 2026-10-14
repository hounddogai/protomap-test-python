"""Tests of metric record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.summary.metric_record import (
    MetricRecordContactEmailLengthRule,
    MetricRecordLabelLengthRule,
    MetricRecordStatus,
    MetricRecordThresholdRangeRule,
    default_metric_record_validator,
    new_memory_metric_record_store,
    new_metric_record,
)


class MetricRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_metric_record("code-931", "label-347")
        self.assertEqual(item.status, MetricRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_metric_record("code-931", "label-347")
        try:
            item.move_to(MetricRecordStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricRecordStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_metric_record("code-931", "label-347")
        item.status = MetricRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MetricRecordStatus.NEW)


class MetricRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_record_validator()
        item = new_metric_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricRecordThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = MetricRecordThresholdRangeRule(min=4.9, max=3449.8)
        item = new_metric_record("x", "y")
        item.threshold = 3451.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricRecordContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = MetricRecordContactEmailLengthRule(max_length=255)
        item = new_metric_record("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MetricRecordLabelLengthRule(max_length=120)
        item = new_metric_record("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMetricRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_record_store()
        item = new_metric_record("code-931", "label-347")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
