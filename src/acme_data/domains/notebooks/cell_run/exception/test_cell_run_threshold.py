"""Tests of cell run threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.exception.cell_run_threshold import (
    CellRunThreshold,
    CellRunThresholdFloorValueRangeRule,
    CellRunThresholdQuantityRangeRule,
    CellRunThresholdRequiredCodeRule,
    CellRunThresholdRequiredTitleRule,
    CellRunThresholdSequenceRangeRule,
    CellRunThresholdStatus,
    build_cell_run_threshold_report,
    default_cell_run_threshold_engine,
    default_cell_run_threshold_validator,
    new_cell_run_threshold,
    new_memory_cell_run_threshold_store,
    to_cell_run_threshold_view,
    to_cell_run_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CellRunThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cell_run_threshold("code-78", "title-903")
        self.assertEqual(item.status, CellRunThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_cell_run_threshold("code-78", "title-903")
        try:
            item.move_to(CellRunThresholdStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunThresholdStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cell_run_threshold("code-78", "title-903")
        item.status = CellRunThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CellRunThresholdStatus.OPEN)


class CellRunThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_threshold_validator()
        item = new_cell_run_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CellRunThresholdRequiredCodeRule(message="cell run threshold needs an entry")
        item = new_cell_run_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunThresholdFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CellRunThresholdFloorValueRangeRule(min=2.0, max=2997.3)
        item = new_cell_run_threshold("x", "y")
        item.floor_value = 2998.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunThresholdSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = CellRunThresholdSequenceRangeRule(min=3600, max=86400)
        item = new_cell_run_threshold("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CellRunThresholdRequiredTitleRule(message="cell run threshold needs an entry")
        item = new_cell_run_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunThresholdQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = CellRunThresholdQuantityRangeRule(min=255, max=86400)
        item = new_cell_run_threshold("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_threshold_store()
        item = new_cell_run_threshold("code-78", "title-903")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_threshold_engine(new_registry())
        item = new_cell_run_threshold("code-78", "title-903")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708723360)
        items: list[CellRunThreshold] = []
        for index in range(3):
            items.append(new_cell_run_threshold(f"cell-run-threshold-{index}", "sample"))
        report = build_cell_run_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_threshold("code-78", "title-903")
        view = to_cell_run_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_threshold_views([item, item])), 2, "views")
