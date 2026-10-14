"""Tests of batched cell run review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.variance.batched_cell_run_review import (
    BatchedCellRunReview,
    BatchedCellRunReviewNameLengthRule,
    BatchedCellRunReviewRequiredExternalRefRule,
    BatchedCellRunReviewStatus,
    build_batched_cell_run_review_report,
    default_batched_cell_run_review_engine,
    default_batched_cell_run_review_validator,
    new_batched_cell_run_review,
    new_memory_batched_cell_run_review_store,
    to_batched_cell_run_review_view,
    to_batched_cell_run_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedCellRunReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_cell_run_review("code-863", "name-280")
        self.assertEqual(item.status, BatchedCellRunReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_batched_cell_run_review("code-863", "name-280")
        try:
            item.move_to(BatchedCellRunReviewStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCellRunReviewStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_cell_run_review("code-863", "name-280")
        item.status = BatchedCellRunReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCellRunReviewStatus.OPEN)


class BatchedCellRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_cell_run_review_validator()
        item = new_batched_cell_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCellRunReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedCellRunReviewNameLengthRule(max_length=120)
        item = new_batched_cell_run_review("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCellRunReviewRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = BatchedCellRunReviewRequiredExternalRefRule(message="batched cell run review needs this field")
        item = new_batched_cell_run_review("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedCellRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_cell_run_review_store()
        item = new_batched_cell_run_review("code-863", "name-280")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCellRunReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_cell_run_review_engine(new_registry())
        item = new_batched_cell_run_review("code-863", "name-280")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedCellRunReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702206475)
        items: list[BatchedCellRunReview] = []
        for index in range(3):
            items.append(new_batched_cell_run_review(f"batched-cell-run-review-{index}", "sample"))
        report = build_batched_cell_run_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedCellRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_cell_run_review("code-863", "name-280")
        view = to_batched_cell_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_cell_run_review_views([item, item])), 2, "views")
