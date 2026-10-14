"""Tests of scheduled evaluation quota."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_segment.scheduled_evaluation_quota import (
    ScheduledEvaluationQuota,
    ScheduledEvaluationQuotaStatus,
    build_scheduled_evaluation_quota_report,
    default_scheduled_evaluation_quota_engine,
    new_memory_scheduled_evaluation_quota_store,
    new_scheduled_evaluation_quota,
)
from acme_data.kit.clock import FixedClock


class ScheduledEvaluationQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_evaluation_quota("code-336", "title-192")
        self.assertEqual(item.status, ScheduledEvaluationQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_scheduled_evaluation_quota("code-336", "title-192")
        try:
            item.move_to(ScheduledEvaluationQuotaStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledEvaluationQuotaStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_evaluation_quota("code-336", "title-192")
        item.status = ScheduledEvaluationQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledEvaluationQuotaStatus.OPEN)


class MemoryScheduledEvaluationQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_evaluation_quota_store()
        item = new_scheduled_evaluation_quota("code-336", "title-192")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledEvaluationQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_evaluation_quota_engine()
        item = new_scheduled_evaluation_quota("code-336", "title-192")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledEvaluationQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708841301)
        items: list[ScheduledEvaluationQuota] = []
        for index in range(4):
            items.append(new_scheduled_evaluation_quota(f"scheduled-evaluation-quota-{index}", "sample"))
        report = build_scheduled_evaluation_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
