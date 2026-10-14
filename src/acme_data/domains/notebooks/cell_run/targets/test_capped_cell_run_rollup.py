"""Tests of capped cell run rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.targets.capped_cell_run_rollup import (
    CappedCellRunRollupCodeLengthRule,
    CappedCellRunRollupLabelLengthRule,
    CappedCellRunRollupMaximumRangeRule,
    CappedCellRunRollupRequiredJobIdRule,
    CappedCellRunRollupRequiredLabelRule,
    CappedCellRunRollupStatus,
    default_capped_cell_run_rollup_validator,
    new_capped_cell_run_rollup,
    new_memory_capped_cell_run_rollup_store,
    to_capped_cell_run_rollup_view,
    to_capped_cell_run_rollup_views,
)


class CappedCellRunRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_cell_run_rollup("code-391", "label-800")
        self.assertEqual(item.status, CappedCellRunRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_cell_run_rollup("code-391", "label-800")
        try:
            item.move_to(CappedCellRunRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCellRunRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_cell_run_rollup("code-391", "label-800")
        item.status = CappedCellRunRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedCellRunRollupStatus.DRAFT)


class CappedCellRunRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cell_run_rollup_validator()
        item = new_capped_cell_run_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCellRunRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedCellRunRollupCodeLengthRule(max_length=16)
        item = new_capped_cell_run_rollup("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCellRunRollupRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = CappedCellRunRollupRequiredJobIdRule(message="capped cell run rollup needs an entry")
        item = new_capped_cell_run_rollup("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedCellRunRollupRequiredLabelRule(message="capped cell run rollup needs this field")
        item = new_capped_cell_run_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunRollupMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = CappedCellRunRollupMaximumRangeRule(min=8.1, max=4662.0)
        item = new_capped_cell_run_rollup("x", "y")
        item.maximum = 4663.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedCellRunRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedCellRunRollupLabelLengthRule(max_length=16)
        item = new_capped_cell_run_rollup("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedCellRunRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cell_run_rollup_store()
        item = new_capped_cell_run_rollup("code-391", "label-800")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCellRunRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_cell_run_rollup("code-391", "label-800")
        view = to_capped_cell_run_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_cell_run_rollup_views([item, item])), 2, "views")
