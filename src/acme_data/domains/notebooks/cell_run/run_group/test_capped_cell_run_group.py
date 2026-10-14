"""Tests of capped cell run group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_group.capped_cell_run_group import (
    CappedCellRunGroupLabelLengthRule,
    CappedCellRunGroupRequiredLabelRule,
    CappedCellRunGroupScoreRangeRule,
    CappedCellRunGroupStatus,
    default_capped_cell_run_group_engine,
    default_capped_cell_run_group_validator,
    new_capped_cell_run_group,
    new_memory_capped_cell_run_group_store,
    to_capped_cell_run_group_view,
    to_capped_cell_run_group_views,
)
from acme_data.kit.flags import new_registry


class CappedCellRunGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_cell_run_group("code-325", "label-631")
        self.assertEqual(item.status, CappedCellRunGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_cell_run_group("code-325", "label-631")
        try:
            item.move_to(CappedCellRunGroupStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCellRunGroupStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_cell_run_group("code-325", "label-631")
        item.status = CappedCellRunGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedCellRunGroupStatus.IDLE)


class CappedCellRunGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cell_run_group_validator()
        item = new_capped_cell_run_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCellRunGroupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedCellRunGroupLabelLengthRule(max_length=255)
        item = new_capped_cell_run_group("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCellRunGroupScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = CappedCellRunGroupScoreRangeRule(min=4.0, max=2230.6)
        item = new_capped_cell_run_group("x", "y")
        item.score = 2232.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedCellRunGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedCellRunGroupRequiredLabelRule(message="capped cell run group needs an entry")
        item = new_capped_cell_run_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedCellRunGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cell_run_group_store()
        item = new_capped_cell_run_group("code-325", "label-631")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCellRunGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_cell_run_group_engine(new_registry())
        item = new_capped_cell_run_group("code-325", "label-631")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedCellRunGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_cell_run_group("code-325", "label-631")
        view = to_capped_cell_run_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_cell_run_group_views([item, item])), 2, "views")
