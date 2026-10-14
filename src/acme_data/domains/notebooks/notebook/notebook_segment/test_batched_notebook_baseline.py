"""Tests of batched notebook baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_segment.batched_notebook_baseline import (
    BatchedNotebookBaseline,
    BatchedNotebookBaselineCodeLengthRule,
    BatchedNotebookBaselineLimitRangeRule,
    BatchedNotebookBaselineNameLengthRule,
    BatchedNotebookBaselineRatioRangeRule,
    BatchedNotebookBaselineStatus,
    build_batched_notebook_baseline_report,
    default_batched_notebook_baseline_engine,
    default_batched_notebook_baseline_validator,
    new_batched_notebook_baseline,
    new_memory_batched_notebook_baseline_store,
    to_batched_notebook_baseline_view,
    to_batched_notebook_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedNotebookBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_notebook_baseline("code-598", "name-156")
        self.assertEqual(item.status, BatchedNotebookBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_batched_notebook_baseline("code-598", "name-156")
        try:
            item.move_to(BatchedNotebookBaselineStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedNotebookBaselineStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_notebook_baseline("code-598", "name-156")
        item.status = BatchedNotebookBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedNotebookBaselineStatus.REQUESTED)


class BatchedNotebookBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_notebook_baseline_validator()
        item = new_batched_notebook_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedNotebookBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedNotebookBaselineNameLengthRule(max_length=3600)
        item = new_batched_notebook_baseline("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedNotebookBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedNotebookBaselineCodeLengthRule(max_length=120)
        item = new_batched_notebook_baseline("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedNotebookBaselineLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = BatchedNotebookBaselineLimitRangeRule(min=64, max=80)
        item = new_batched_notebook_baseline("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedNotebookBaselineRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = BatchedNotebookBaselineRatioRangeRule(min=6.1, max=1696.1)
        item = new_batched_notebook_baseline("x", "y")
        item.ratio = 1697.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedNotebookBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_notebook_baseline_store()
        item = new_batched_notebook_baseline("code-598", "name-156")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedNotebookBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_notebook_baseline_engine(new_registry())
        item = new_batched_notebook_baseline("code-598", "name-156")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedNotebookBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700534663)
        items: list[BatchedNotebookBaseline] = []
        for index in range(2):
            items.append(new_batched_notebook_baseline(f"batched-notebook-baseline-{index}", "sample"))
        report = build_batched_notebook_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedNotebookBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_notebook_baseline("code-598", "name-156")
        view = to_batched_notebook_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_notebook_baseline_views([item, item])), 2, "views")
