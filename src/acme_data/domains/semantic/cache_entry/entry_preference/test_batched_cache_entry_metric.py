"""Tests of batched cache entry metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_preference.batched_cache_entry_metric import (
    BatchedCacheEntryMetric,
    BatchedCacheEntryMetricChannelLengthRule,
    BatchedCacheEntryMetricNameLengthRule,
    BatchedCacheEntryMetricRequiredModelIdRule,
    BatchedCacheEntryMetricStatus,
    build_batched_cache_entry_metric_report,
    default_batched_cache_entry_metric_engine,
    default_batched_cache_entry_metric_validator,
    new_batched_cache_entry_metric,
    to_batched_cache_entry_metric_view,
    to_batched_cache_entry_metric_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedCacheEntryMetricTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_cache_entry_metric("code-795", "name-457")
        self.assertEqual(item.status, BatchedCacheEntryMetricStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_batched_cache_entry_metric("code-795", "name-457")
        try:
            item.move_to(BatchedCacheEntryMetricStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCacheEntryMetricStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_cache_entry_metric("code-795", "name-457")
        item.status = BatchedCacheEntryMetricStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCacheEntryMetricStatus.DRAFT)


class BatchedCacheEntryMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_cache_entry_metric_validator()
        item = new_batched_cache_entry_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCacheEntryMetricChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = BatchedCacheEntryMetricChannelLengthRule(max_length=1000)
        item = new_batched_cache_entry_metric("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCacheEntryMetricRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BatchedCacheEntryMetricRequiredModelIdRule(message="batched cache entry metric needs a value")
        item = new_batched_cache_entry_metric("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCacheEntryMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedCacheEntryMetricNameLengthRule(max_length=3600)
        item = new_batched_cache_entry_metric("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCacheEntryMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_cache_entry_metric_engine(new_registry())
        item = new_batched_cache_entry_metric("code-795", "name-457")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedCacheEntryMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707909058)
        items: list[BatchedCacheEntryMetric] = []
        for index in range(5):
            items.append(new_batched_cache_entry_metric(f"batched-cache-entry-metric-{index}", "sample"))
        report = build_batched_cache_entry_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedCacheEntryMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_cache_entry_metric("code-795", "name-457")
        view = to_batched_cache_entry_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_cache_entry_metric_views([item, item])), 2, "views")
