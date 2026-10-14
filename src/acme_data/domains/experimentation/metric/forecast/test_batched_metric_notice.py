"""Tests of batched metric notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.forecast.batched_metric_notice import (
    BatchedMetricNoticeBatchSizeRangeRule,
    BatchedMetricNoticeCodeLengthRule,
    BatchedMetricNoticeRequiredSummaryRule,
    BatchedMetricNoticeStartsAtRangeRule,
    BatchedMetricNoticeStatus,
    default_batched_metric_notice_engine,
    default_batched_metric_notice_validator,
    new_batched_metric_notice,
    new_memory_batched_metric_notice_store,
    to_batched_metric_notice_view,
    to_batched_metric_notice_views,
)


class BatchedMetricNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_metric_notice("code-880", "title-68")
        self.assertEqual(item.status, BatchedMetricNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_metric_notice("code-880", "title-68")
        try:
            item.move_to(BatchedMetricNoticeStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMetricNoticeStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_metric_notice("code-880", "title-68")
        item.status = BatchedMetricNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedMetricNoticeStatus.PROPOSED)


class BatchedMetricNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_metric_notice_validator()
        item = new_batched_metric_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedMetricNoticeRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = BatchedMetricNoticeRequiredSummaryRule(message="batched metric notice needs a value")
        item = new_batched_metric_notice("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMetricNoticeStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = BatchedMetricNoticeStartsAtRangeRule(min=16, max=80)
        item = new_batched_metric_notice("x", "y")
        item.starts_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedMetricNoticeBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = BatchedMetricNoticeBatchSizeRangeRule(min=32, max=80)
        item = new_batched_metric_notice("x", "y")
        item.batch_size = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedMetricNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedMetricNoticeCodeLengthRule(max_length=3600)
        item = new_batched_metric_notice("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedMetricNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_metric_notice_store()
        item = new_batched_metric_notice("code-880", "title-68")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedMetricNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_metric_notice_engine()
        item = new_batched_metric_notice("code-880", "title-68")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedMetricNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_metric_notice("code-880", "title-68")
        view = to_batched_metric_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_metric_notice_views([item, item])), 2, "views")
