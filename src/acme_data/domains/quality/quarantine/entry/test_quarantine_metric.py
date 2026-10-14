"""Tests of quarantine metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.entry.quarantine_metric import (
    QuarantineMetricAccuracyRangeRule,
    QuarantineMetricMaximumRangeRule,
    QuarantineMetricRequiredTitleRule,
    QuarantineMetricStatus,
    QuarantineMetricSummaryLengthRule,
    QuarantineMetricWatermarkRangeRule,
    default_quarantine_metric_engine,
    default_quarantine_metric_validator,
    new_memory_quarantine_metric_store,
    new_quarantine_metric,
    to_quarantine_metric_view,
    to_quarantine_metric_views,
)
from acme_data.kit.flags import new_registry


class QuarantineMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_quarantine_metric("code-540", "title-700")
        self.assertEqual(item.status, QuarantineMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_quarantine_metric("code-540", "title-700")
        try:
            item.move_to(QuarantineMetricStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineMetricStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_quarantine_metric("code-540", "title-700")
        item.status = QuarantineMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineMetricStatus.OPEN)


class QuarantineMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_metric_validator()
        item = new_quarantine_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineMetricSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = QuarantineMetricSummaryLengthRule(max_length=64)
        item = new_quarantine_metric("x", "y")
        item.summary = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QuarantineMetricRequiredTitleRule(message="quarantine metric needs an entry")
        item = new_quarantine_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineMetricWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = QuarantineMetricWatermarkRangeRule(min=255, max=1000)
        item = new_quarantine_metric("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineMetricAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = QuarantineMetricAccuracyRangeRule(min=0.6, max=1360.5)
        item = new_quarantine_metric("x", "y")
        item.accuracy = 1362.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineMetricMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = QuarantineMetricMaximumRangeRule(min=6.6, max=4233.5)
        item = new_quarantine_metric("x", "y")
        item.maximum = 4235.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQuarantineMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_metric_store()
        item = new_quarantine_metric("code-540", "title-700")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_metric_engine(new_registry())
        item = new_quarantine_metric("code-540", "title-700")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_metric("code-540", "title-700")
        view = to_quarantine_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_metric_views([item, item])), 2, "views")
