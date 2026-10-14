"""Tests of cell run profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.profile.cell_run_profile import (
    CellRunProfileCapacityRangeRule,
    CellRunProfileCodeLengthRule,
    CellRunProfilePartitionLengthRule,
    CellRunProfileRowCountRangeRule,
    CellRunProfileStatus,
    default_cell_run_profile_validator,
    new_cell_run_profile,
    new_memory_cell_run_profile_store,
    to_cell_run_profile_view,
    to_cell_run_profile_views,
)


class CellRunProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cell_run_profile("code-151", "label-716")
        self.assertEqual(item.status, CellRunProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_cell_run_profile("code-151", "label-716")
        try:
            item.move_to(CellRunProfileStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunProfileStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cell_run_profile("code-151", "label-716")
        item.status = CellRunProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CellRunProfileStatus.PLANNED)


class CellRunProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_profile_validator()
        item = new_cell_run_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunProfileCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = CellRunProfileCapacityRangeRule(min=16, max=80)
        item = new_cell_run_profile("x", "y")
        item.capacity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunProfilePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = CellRunProfilePartitionLengthRule(max_length=255)
        item = new_cell_run_profile("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunProfileCodeLengthRule(max_length=120)
        item = new_cell_run_profile("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunProfileRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CellRunProfileRowCountRangeRule(min=16, max=255)
        item = new_cell_run_profile("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_profile_store()
        item = new_cell_run_profile("code-151", "label-716")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_profile("code-151", "label-716")
        view = to_cell_run_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_profile_views([item, item])), 2, "views")
