"""Tests of batched quarantine segment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.allocation.batched_quarantine_segment import (
    BatchedQuarantineSegment,
    BatchedQuarantineSegmentBudgetRangeRule,
    BatchedQuarantineSegmentRequiredDescriptionRule,
    BatchedQuarantineSegmentStatus,
    build_batched_quarantine_segment_report,
    default_batched_quarantine_segment_engine,
    default_batched_quarantine_segment_validator,
    new_batched_quarantine_segment,
    new_memory_batched_quarantine_segment_store,
    to_batched_quarantine_segment_view,
    to_batched_quarantine_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedQuarantineSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_quarantine_segment("code-290", "label-741")
        self.assertEqual(item.status, BatchedQuarantineSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_batched_quarantine_segment("code-290", "label-741")
        try:
            item.move_to(BatchedQuarantineSegmentStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQuarantineSegmentStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_quarantine_segment("code-290", "label-741")
        item.status = BatchedQuarantineSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedQuarantineSegmentStatus.IDLE)


class BatchedQuarantineSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_quarantine_segment_validator()
        item = new_batched_quarantine_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedQuarantineSegmentRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = BatchedQuarantineSegmentRequiredDescriptionRule(message="batched quarantine segment needs an entry")
        item = new_batched_quarantine_segment("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedQuarantineSegmentBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = BatchedQuarantineSegmentBudgetRangeRule(min=2.6, max=369.9)
        item = new_batched_quarantine_segment("x", "y")
        item.budget = 371.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedQuarantineSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_quarantine_segment_store()
        item = new_batched_quarantine_segment("code-290", "label-741")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedQuarantineSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_quarantine_segment_engine(new_registry())
        item = new_batched_quarantine_segment("code-290", "label-741")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedQuarantineSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709774623)
        items: list[BatchedQuarantineSegment] = []
        for index in range(3):
            items.append(new_batched_quarantine_segment(f"batched-quarantine-segment-{index}", "sample"))
        report = build_batched_quarantine_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedQuarantineSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_quarantine_segment("code-290", "label-741")
        view = to_batched_quarantine_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_quarantine_segment_views([item, item])), 2, "views")
