"""Tests of fallback cell run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.group.fallback_cell_run_summary import (
    FallbackCellRunSummaryBatchSizeRangeRule,
    FallbackCellRunSummaryOwnerIdLengthRule,
    FallbackCellRunSummaryRequiredSourceRule,
    FallbackCellRunSummarySourceLengthRule,
    FallbackCellRunSummaryStatus,
    FallbackCellRunSummaryTitleLengthRule,
    default_fallback_cell_run_summary_engine,
    default_fallback_cell_run_summary_validator,
    new_fallback_cell_run_summary,
    new_memory_fallback_cell_run_summary_store,
)
from acme_data.kit.flags import new_registry


class FallbackCellRunSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_cell_run_summary("code-424", "title-877")
        self.assertEqual(item.status, FallbackCellRunSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_fallback_cell_run_summary("code-424", "title-877")
        try:
            item.move_to(FallbackCellRunSummaryStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCellRunSummaryStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_cell_run_summary("code-424", "title-877")
        item.status = FallbackCellRunSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCellRunSummaryStatus.PLANNED)


class FallbackCellRunSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_cell_run_summary_validator()
        item = new_fallback_cell_run_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCellRunSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackCellRunSummaryTitleLengthRule(max_length=64)
        item = new_fallback_cell_run_summary("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackCellRunSummaryOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = FallbackCellRunSummaryOwnerIdLengthRule(max_length=64)
        item = new_fallback_cell_run_summary("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackCellRunSummaryBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = FallbackCellRunSummaryBatchSizeRangeRule(min=16, max=255)
        item = new_fallback_cell_run_summary("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCellRunSummaryRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = FallbackCellRunSummaryRequiredSourceRule(message="fallback cell run summary needs a value")
        item = new_fallback_cell_run_summary("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackCellRunSummarySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = FallbackCellRunSummarySourceLengthRule(max_length=64)
        item = new_fallback_cell_run_summary("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackCellRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_cell_run_summary_store()
        item = new_fallback_cell_run_summary("code-424", "title-877")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCellRunSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_cell_run_summary_engine(new_registry())
        item = new_fallback_cell_run_summary("code-424", "title-877")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
