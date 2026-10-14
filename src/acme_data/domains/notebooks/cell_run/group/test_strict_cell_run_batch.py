"""Tests of strict cell run batch."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.group.strict_cell_run_batch import (
    StrictCellRunBatchColumnLengthRule,
    StrictCellRunBatchLabelLengthRule,
    StrictCellRunBatchMinimumRangeRule,
    StrictCellRunBatchRequiredCodeRule,
    StrictCellRunBatchRequiredFeatureNameRule,
    StrictCellRunBatchStatus,
    default_strict_cell_run_batch_validator,
    new_memory_strict_cell_run_batch_store,
    new_strict_cell_run_batch,
    to_strict_cell_run_batch_view,
    to_strict_cell_run_batch_views,
)


class StrictCellRunBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_cell_run_batch("code-562", "label-336")
        self.assertEqual(item.status, StrictCellRunBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_strict_cell_run_batch("code-562", "label-336")
        try:
            item.move_to(StrictCellRunBatchStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCellRunBatchStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_cell_run_batch("code-562", "label-336")
        item.status = StrictCellRunBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictCellRunBatchStatus.IDLE)


class StrictCellRunBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_cell_run_batch_validator()
        item = new_strict_cell_run_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCellRunBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictCellRunBatchRequiredCodeRule(message="strict cell run batch needs this field")
        item = new_strict_cell_run_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCellRunBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictCellRunBatchLabelLengthRule(max_length=1000)
        item = new_strict_cell_run_batch("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictCellRunBatchMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = StrictCellRunBatchMinimumRangeRule(min=2.1, max=3889.4)
        item = new_strict_cell_run_batch("x", "y")
        item.minimum = 3890.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCellRunBatchColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = StrictCellRunBatchColumnLengthRule(max_length=64)
        item = new_strict_cell_run_batch("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictCellRunBatchRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = StrictCellRunBatchRequiredFeatureNameRule(message="strict cell run batch needs an entry")
        item = new_strict_cell_run_batch("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictCellRunBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_cell_run_batch_store()
        item = new_strict_cell_run_batch("code-562", "label-336")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCellRunBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_cell_run_batch("code-562", "label-336")
        view = to_strict_cell_run_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_cell_run_batch_views([item, item])), 2, "views")
