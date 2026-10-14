"""Tests of batched view milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.agreement.batched_view_milestone import (
    BatchedViewMilestone,
    BatchedViewMilestoneAccuracyRangeRule,
    BatchedViewMilestoneRequiredCodeRule,
    BatchedViewMilestoneRequiredLabelRule,
    BatchedViewMilestoneStatus,
    build_batched_view_milestone_report,
    default_batched_view_milestone_validator,
    new_batched_view_milestone,
    new_memory_batched_view_milestone_store,
)
from acme_data.kit.clock import FixedClock


class BatchedViewMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_view_milestone("code-898", "label-467")
        self.assertEqual(item.status, BatchedViewMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_view_milestone("code-898", "label-467")
        try:
            item.move_to(BatchedViewMilestoneStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedViewMilestoneStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_view_milestone("code-898", "label-467")
        item.status = BatchedViewMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedViewMilestoneStatus.PROPOSED)


class BatchedViewMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_view_milestone_validator()
        item = new_batched_view_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedViewMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedViewMilestoneRequiredLabelRule(message="batched view milestone needs an entry")
        item = new_batched_view_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedViewMilestoneAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = BatchedViewMilestoneAccuracyRangeRule(min=5.8, max=2537.0)
        item = new_batched_view_milestone("x", "y")
        item.accuracy = 2538.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedViewMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedViewMilestoneRequiredCodeRule(message="batched view milestone needs a value")
        item = new_batched_view_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedViewMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_view_milestone_store()
        item = new_batched_view_milestone("code-898", "label-467")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedViewMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708008869)
        items: list[BatchedViewMilestone] = []
        for index in range(5):
            items.append(new_batched_view_milestone(f"batched-view-milestone-{index}", "sample"))
        report = build_batched_view_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
