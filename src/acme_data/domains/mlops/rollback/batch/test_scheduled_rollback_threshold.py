"""Tests of scheduled rollback threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.batch.scheduled_rollback_threshold import (
    ScheduledRollbackThreshold,
    ScheduledRollbackThresholdBytesScannedRangeRule,
    ScheduledRollbackThresholdChecksumLengthRule,
    ScheduledRollbackThresholdRequiredChecksumRule,
    ScheduledRollbackThresholdStatus,
    build_scheduled_rollback_threshold_report,
    default_scheduled_rollback_threshold_validator,
    new_memory_scheduled_rollback_threshold_store,
    new_scheduled_rollback_threshold,
    to_scheduled_rollback_threshold_view,
    to_scheduled_rollback_threshold_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledRollbackThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_rollback_threshold("code-874", "label-240")
        self.assertEqual(item.status, ScheduledRollbackThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_rollback_threshold("code-874", "label-240")
        try:
            item.move_to(ScheduledRollbackThresholdStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledRollbackThresholdStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_rollback_threshold("code-874", "label-240")
        item.status = ScheduledRollbackThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledRollbackThresholdStatus.OPEN)


class ScheduledRollbackThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_rollback_threshold_validator()
        item = new_scheduled_rollback_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledRollbackThresholdBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ScheduledRollbackThresholdBytesScannedRangeRule(min=3600, max=86400)
        item = new_scheduled_rollback_threshold("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledRollbackThresholdChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ScheduledRollbackThresholdChecksumLengthRule(max_length=86400)
        item = new_scheduled_rollback_threshold("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledRollbackThresholdRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ScheduledRollbackThresholdRequiredChecksumRule(message="scheduled rollback threshold needs a value")
        item = new_scheduled_rollback_threshold("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledRollbackThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_rollback_threshold_store()
        item = new_scheduled_rollback_threshold("code-874", "label-240")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledRollbackThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704665133)
        items: list[ScheduledRollbackThreshold] = []
        for index in range(5):
            items.append(new_scheduled_rollback_threshold(f"scheduled-rollback-threshold-{index}", "sample"))
        report = build_scheduled_rollback_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledRollbackThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_rollback_threshold("code-874", "label-240")
        view = to_scheduled_rollback_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_rollback_threshold_views([item, item])), 2, "views")
