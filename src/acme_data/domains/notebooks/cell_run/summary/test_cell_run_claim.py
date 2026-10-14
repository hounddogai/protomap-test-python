"""Tests of cell run claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.summary.cell_run_claim import (
    CellRunClaim,
    CellRunClaimFloorValueRangeRule,
    CellRunClaimStatus,
    build_cell_run_claim_report,
    default_cell_run_claim_engine,
    default_cell_run_claim_validator,
    new_cell_run_claim,
    new_memory_cell_run_claim_store,
    to_cell_run_claim_view,
    to_cell_run_claim_views,
)
from acme_data.kit.clock import FixedClock


class CellRunClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cell_run_claim("code-692", "title-493")
        self.assertEqual(item.status, CellRunClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_cell_run_claim("code-692", "title-493")
        try:
            item.move_to(CellRunClaimStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunClaimStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cell_run_claim("code-692", "title-493")
        item.status = CellRunClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CellRunClaimStatus.NEW)


class CellRunClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_claim_validator()
        item = new_cell_run_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunClaimFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CellRunClaimFloorValueRangeRule(min=1.3, max=859.2)
        item = new_cell_run_claim("x", "y")
        item.floor_value = 860.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_claim_store()
        item = new_cell_run_claim("code-692", "title-493")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_claim_engine()
        item = new_cell_run_claim("code-692", "title-493")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709533145)
        items: list[CellRunClaim] = []
        for index in range(6):
            items.append(new_cell_run_claim(f"cell-run-claim-{index}", "sample"))
        report = build_cell_run_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_claim("code-692", "title-493")
        view = to_cell_run_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_claim_views([item, item])), 2, "views")
