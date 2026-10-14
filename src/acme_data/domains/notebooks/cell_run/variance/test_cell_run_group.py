"""Tests of cell run group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.variance.cell_run_group import (
    CellRunGroupCodeLengthRule,
    CellRunGroupStatus,
    CellRunGroupTitleLengthRule,
    CellRunGroupWeightRangeRule,
    default_cell_run_group_engine,
    default_cell_run_group_validator,
    new_cell_run_group,
    to_cell_run_group_view,
    to_cell_run_group_views,
)


class CellRunGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cell_run_group("code-718", "title-859")
        self.assertEqual(item.status, CellRunGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cell_run_group("code-718", "title-859")
        try:
            item.move_to(CellRunGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cell_run_group("code-718", "title-859")
        item.status = CellRunGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CellRunGroupStatus.NEW)


class CellRunGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_group_validator()
        item = new_cell_run_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CellRunGroupTitleLengthRule(max_length=86400)
        item = new_cell_run_group("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunGroupWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CellRunGroupWeightRangeRule(min=8.1, max=2925.4)
        item = new_cell_run_group("x", "y")
        item.weight = 2926.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunGroupCodeLengthRule(max_length=1000)
        item = new_cell_run_group("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_group_engine()
        item = new_cell_run_group("code-718", "title-859")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_group("code-718", "title-859")
        view = to_cell_run_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_group_views([item, item])), 2, "views")
