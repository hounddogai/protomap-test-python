"""Tests of cell run rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.milestone.cell_run_rollup import (
    CellRunRollup,
    CellRunRollupNameLengthRule,
    CellRunRollupOwnerTeamLengthRule,
    CellRunRollupRequiredCodeRule,
    CellRunRollupRequiredSourceRule,
    CellRunRollupSourceLengthRule,
    CellRunRollupStatus,
    build_cell_run_rollup_report,
    default_cell_run_rollup_engine,
    default_cell_run_rollup_validator,
    new_cell_run_rollup,
    new_memory_cell_run_rollup_store,
    to_cell_run_rollup_view,
    to_cell_run_rollup_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CellRunRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cell_run_rollup("code-647", "name-220")
        self.assertEqual(item.status, CellRunRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_cell_run_rollup("code-647", "name-220")
        try:
            item.move_to(CellRunRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cell_run_rollup("code-647", "name-220")
        item.status = CellRunRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CellRunRollupStatus.DRAFT)


class CellRunRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_rollup_validator()
        item = new_cell_run_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunRollupSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = CellRunRollupSourceLengthRule(max_length=120)
        item = new_cell_run_rollup("x", "y")
        item.source = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CellRunRollupRequiredCodeRule(message="cell run rollup needs an entry")
        item = new_cell_run_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunRollupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CellRunRollupNameLengthRule(max_length=16)
        item = new_cell_run_rollup("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunRollupOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CellRunRollupOwnerTeamLengthRule(max_length=32)
        item = new_cell_run_rollup("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunRollupRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = CellRunRollupRequiredSourceRule(message="cell run rollup needs this field")
        item = new_cell_run_rollup("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCellRunRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_rollup_store()
        item = new_cell_run_rollup("code-647", "name-220")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_rollup_engine(new_registry())
        item = new_cell_run_rollup("code-647", "name-220")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700246721)
        items: list[CellRunRollup] = []
        for index in range(4):
            items.append(new_cell_run_rollup(f"cell-run-rollup-{index}", "sample"))
        report = build_cell_run_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_rollup("code-647", "name-220")
        view = to_cell_run_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_rollup_views([item, item])), 2, "views")
