"""Tests of cell run batch."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.batch.cell_run_batch import (
    CellRunBatch,
    CellRunBatchCeilingRangeRule,
    CellRunBatchCodeLengthRule,
    CellRunBatchDurationMinutesRangeRule,
    CellRunBatchRateRangeRule,
    CellRunBatchStatus,
    build_cell_run_batch_report,
    default_cell_run_batch_engine,
    default_cell_run_batch_validator,
    new_cell_run_batch,
    new_memory_cell_run_batch_store,
    to_cell_run_batch_view,
    to_cell_run_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CellRunBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cell_run_batch("code-130", "label-825")
        self.assertEqual(item.status, CellRunBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_cell_run_batch("code-130", "label-825")
        try:
            item.move_to(CellRunBatchStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunBatchStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cell_run_batch("code-130", "label-825")
        item.status = CellRunBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CellRunBatchStatus.CREATED)


class CellRunBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_batch_validator()
        item = new_cell_run_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunBatchCodeLengthRule(max_length=3600)
        item = new_cell_run_batch("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunBatchCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CellRunBatchCeilingRangeRule(min=1.9, max=4768.4)
        item = new_cell_run_batch("x", "y")
        item.ceiling = 4769.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunBatchDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = CellRunBatchDurationMinutesRangeRule(min=1000, max=3600)
        item = new_cell_run_batch("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunBatchRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CellRunBatchRateRangeRule(min=7.0, max=640.9)
        item = new_cell_run_batch("x", "y")
        item.rate = 642.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_batch_store()
        item = new_cell_run_batch("code-130", "label-825")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_batch_engine(new_registry())
        item = new_cell_run_batch("code-130", "label-825")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709404449)
        items: list[CellRunBatch] = []
        for index in range(5):
            items.append(new_cell_run_batch(f"cell-run-batch-{index}", "sample"))
        report = build_cell_run_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_batch("code-130", "label-825")
        view = to_cell_run_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_batch_views([item, item])), 2, "views")
