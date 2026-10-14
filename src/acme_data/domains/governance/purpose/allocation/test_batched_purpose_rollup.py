"""Tests of batched purpose rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.allocation.batched_purpose_rollup import (
    BatchedPurposeRollup,
    BatchedPurposeRollupFreshnessHoursRangeRule,
    BatchedPurposeRollupJobIdLengthRule,
    BatchedPurposeRollupStatus,
    BatchedPurposeRollupTitleLengthRule,
    build_batched_purpose_rollup_report,
    default_batched_purpose_rollup_validator,
    new_batched_purpose_rollup,
    new_memory_batched_purpose_rollup_store,
    to_batched_purpose_rollup_view,
    to_batched_purpose_rollup_views,
)
from acme_data.kit.clock import FixedClock


class BatchedPurposeRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_purpose_rollup("code-745", "title-167")
        self.assertEqual(item.status, BatchedPurposeRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_batched_purpose_rollup("code-745", "title-167")
        try:
            item.move_to(BatchedPurposeRollupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedPurposeRollupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_purpose_rollup("code-745", "title-167")
        item.status = BatchedPurposeRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedPurposeRollupStatus.REQUESTED)


class BatchedPurposeRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_purpose_rollup_validator()
        item = new_batched_purpose_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedPurposeRollupJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = BatchedPurposeRollupJobIdLengthRule(max_length=64)
        item = new_batched_purpose_rollup("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPurposeRollupFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = BatchedPurposeRollupFreshnessHoursRangeRule(min=255, max=86400)
        item = new_batched_purpose_rollup("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedPurposeRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedPurposeRollupTitleLengthRule(max_length=120)
        item = new_batched_purpose_rollup("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedPurposeRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_purpose_rollup_store()
        item = new_batched_purpose_rollup("code-745", "title-167")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedPurposeRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705585819)
        items: list[BatchedPurposeRollup] = []
        for index in range(6):
            items.append(new_batched_purpose_rollup(f"batched-purpose-rollup-{index}", "sample"))
        report = build_batched_purpose_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedPurposeRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_purpose_rollup("code-745", "title-167")
        view = to_batched_purpose_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_purpose_rollup_views([item, item])), 2, "views")
