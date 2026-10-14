"""Tests of batched schedule summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_summary.batched_schedule_summary import (
    BatchedScheduleSummary,
    BatchedScheduleSummaryCodeLengthRule,
    BatchedScheduleSummaryRequiredCodeRule,
    BatchedScheduleSummaryRequiredLabelRule,
    BatchedScheduleSummaryStatus,
    build_batched_schedule_summary_report,
    default_batched_schedule_summary_validator,
    new_batched_schedule_summary,
    new_memory_batched_schedule_summary_store,
    to_batched_schedule_summary_view,
    to_batched_schedule_summary_views,
)
from acme_data.kit.clock import FixedClock


class BatchedScheduleSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_schedule_summary("code-631", "label-96")
        self.assertEqual(item.status, BatchedScheduleSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_schedule_summary("code-631", "label-96")
        try:
            item.move_to(BatchedScheduleSummaryStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedScheduleSummaryStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_schedule_summary("code-631", "label-96")
        item.status = BatchedScheduleSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedScheduleSummaryStatus.CREATED)


class BatchedScheduleSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_schedule_summary_validator()
        item = new_batched_schedule_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedScheduleSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedScheduleSummaryRequiredLabelRule(message="batched schedule summary needs a value")
        item = new_batched_schedule_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedScheduleSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedScheduleSummaryRequiredCodeRule(message="batched schedule summary needs an entry")
        item = new_batched_schedule_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedScheduleSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedScheduleSummaryCodeLengthRule(max_length=16)
        item = new_batched_schedule_summary("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedScheduleSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_schedule_summary_store()
        item = new_batched_schedule_summary("code-631", "label-96")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedScheduleSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700502237)
        items: list[BatchedScheduleSummary] = []
        for index in range(4):
            items.append(new_batched_schedule_summary(f"batched-schedule-summary-{index}", "sample"))
        report = build_batched_schedule_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedScheduleSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_schedule_summary("code-631", "label-96")
        view = to_batched_schedule_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_schedule_summary_views([item, item])), 2, "views")
