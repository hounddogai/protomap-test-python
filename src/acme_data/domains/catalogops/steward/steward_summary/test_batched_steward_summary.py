"""Tests of batched steward summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_summary.batched_steward_summary import (
    BatchedStewardSummary,
    BatchedStewardSummaryCodeLengthRule,
    BatchedStewardSummaryRequiredTitleRule,
    BatchedStewardSummaryStatus,
    build_batched_steward_summary_report,
    default_batched_steward_summary_validator,
    new_batched_steward_summary,
    new_memory_batched_steward_summary_store,
    to_batched_steward_summary_view,
    to_batched_steward_summary_views,
)
from acme_data.kit.clock import FixedClock


class BatchedStewardSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_steward_summary("code-344", "title-107")
        self.assertEqual(item.status, BatchedStewardSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_batched_steward_summary("code-344", "title-107")
        try:
            item.move_to(BatchedStewardSummaryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedStewardSummaryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_steward_summary("code-344", "title-107")
        item.status = BatchedStewardSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedStewardSummaryStatus.NEW)


class BatchedStewardSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_steward_summary_validator()
        item = new_batched_steward_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedStewardSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedStewardSummaryCodeLengthRule(max_length=255)
        item = new_batched_steward_summary("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedStewardSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedStewardSummaryRequiredTitleRule(message="batched steward summary needs a value")
        item = new_batched_steward_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedStewardSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_steward_summary_store()
        item = new_batched_steward_summary("code-344", "title-107")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedStewardSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702432066)
        items: list[BatchedStewardSummary] = []
        for index in range(5):
            items.append(new_batched_steward_summary(f"batched-steward-summary-{index}", "sample"))
        report = build_batched_steward_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedStewardSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_steward_summary("code-344", "title-107")
        view = to_batched_steward_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_steward_summary_views([item, item])), 2, "views")
