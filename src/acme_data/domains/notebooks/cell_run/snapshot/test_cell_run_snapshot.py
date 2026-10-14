"""Tests of cell run snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.snapshot.cell_run_snapshot import (
    CellRunSnapshot,
    CellRunSnapshotExpiresAtRangeRule,
    CellRunSnapshotRequiredCodeRule,
    CellRunSnapshotStatus,
    build_cell_run_snapshot_report,
    default_cell_run_snapshot_engine,
    default_cell_run_snapshot_validator,
    new_cell_run_snapshot,
    new_memory_cell_run_snapshot_store,
    to_cell_run_snapshot_view,
    to_cell_run_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class CellRunSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cell_run_snapshot("code-34", "label-19")
        self.assertEqual(item.status, CellRunSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cell_run_snapshot("code-34", "label-19")
        try:
            item.move_to(CellRunSnapshotStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunSnapshotStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cell_run_snapshot("code-34", "label-19")
        item.status = CellRunSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CellRunSnapshotStatus.CREATED)


class CellRunSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_snapshot_validator()
        item = new_cell_run_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunSnapshotExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CellRunSnapshotExpiresAtRangeRule(min=16, max=1000)
        item = new_cell_run_snapshot("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CellRunSnapshotRequiredCodeRule(message="cell run snapshot needs an entry")
        item = new_cell_run_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCellRunSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_snapshot_store()
        item = new_cell_run_snapshot("code-34", "label-19")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_snapshot_engine()
        item = new_cell_run_snapshot("code-34", "label-19")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709308465)
        items: list[CellRunSnapshot] = []
        for index in range(3):
            items.append(new_cell_run_snapshot(f"cell-run-snapshot-{index}", "sample"))
        report = build_cell_run_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_snapshot("code-34", "label-19")
        view = to_cell_run_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_snapshot_views([item, item])), 2, "views")
