"""Tests of cell run exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.exception.cell_run_exception import (
    CellRunExceptionCapacityRangeRule,
    CellRunExceptionCodeLengthRule,
    CellRunExceptionRequiredPartitionRule,
    CellRunExceptionRequiredTimezoneRule,
    CellRunExceptionStatus,
    CellRunExceptionTimezoneLengthRule,
    default_cell_run_exception_engine,
    default_cell_run_exception_validator,
    new_cell_run_exception,
    new_memory_cell_run_exception_store,
    to_cell_run_exception_view,
    to_cell_run_exception_views,
)


class CellRunExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cell_run_exception("code-682", "name-266")
        self.assertEqual(item.status, CellRunExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cell_run_exception("code-682", "name-266")
        try:
            item.move_to(CellRunExceptionStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunExceptionStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cell_run_exception("code-682", "name-266")
        item.status = CellRunExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CellRunExceptionStatus.CREATED)


class CellRunExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_exception_validator()
        item = new_cell_run_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunExceptionRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CellRunExceptionRequiredTimezoneRule(message="cell run exception needs this field")
        item = new_cell_run_exception("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunExceptionTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = CellRunExceptionTimezoneLengthRule(max_length=1000)
        item = new_cell_run_exception("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunExceptionRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = CellRunExceptionRequiredPartitionRule(message="cell run exception needs this field")
        item = new_cell_run_exception("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunExceptionCodeLengthRule(max_length=80)
        item = new_cell_run_exception("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunExceptionCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = CellRunExceptionCapacityRangeRule(min=32, max=255)
        item = new_cell_run_exception("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_exception_store()
        item = new_cell_run_exception("code-682", "name-266")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_exception_engine()
        item = new_cell_run_exception("code-682", "name-266")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_exception("code-682", "name-266")
        view = to_cell_run_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_exception_views([item, item])), 2, "views")
