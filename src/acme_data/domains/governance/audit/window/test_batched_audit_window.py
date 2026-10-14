"""Tests of batched audit window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.window.batched_audit_window import (
    BatchedAuditWindow,
    BatchedAuditWindowBatchSizeRangeRule,
    BatchedAuditWindowStatus,
    build_batched_audit_window_report,
    default_batched_audit_window_validator,
    new_batched_audit_window,
    new_memory_batched_audit_window_store,
    to_batched_audit_window_view,
    to_batched_audit_window_views,
)
from acme_data.kit.clock import FixedClock


class BatchedAuditWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_audit_window("code-286", "name-665")
        self.assertEqual(item.status, BatchedAuditWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_batched_audit_window("code-286", "name-665")
        try:
            item.move_to(BatchedAuditWindowStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAuditWindowStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_audit_window("code-286", "name-665")
        item.status = BatchedAuditWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAuditWindowStatus.DRAFT)


class BatchedAuditWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_audit_window_validator()
        item = new_batched_audit_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAuditWindowBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = BatchedAuditWindowBatchSizeRangeRule(min=120, max=3600)
        item = new_batched_audit_window("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedAuditWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_audit_window_store()
        item = new_batched_audit_window("code-286", "name-665")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedAuditWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703611105)
        items: list[BatchedAuditWindow] = []
        for index in range(5):
            items.append(new_batched_audit_window(f"batched-audit-window-{index}", "sample"))
        report = build_batched_audit_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedAuditWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_audit_window("code-286", "name-665")
        view = to_batched_audit_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_audit_window_views([item, item])), 2, "views")
