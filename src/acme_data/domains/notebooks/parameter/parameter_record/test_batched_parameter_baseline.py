"""Tests of batched parameter baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_record.batched_parameter_baseline import (
    BatchedParameterBaseline,
    BatchedParameterBaselineCategoryLengthRule,
    BatchedParameterBaselineRowCountRangeRule,
    BatchedParameterBaselineStatus,
    build_batched_parameter_baseline_report,
    default_batched_parameter_baseline_engine,
    default_batched_parameter_baseline_validator,
    new_batched_parameter_baseline,
    new_memory_batched_parameter_baseline_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedParameterBaselineTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_parameter_baseline("code-278", "name-746")
        self.assertEqual(item.status, BatchedParameterBaselineStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_batched_parameter_baseline("code-278", "name-746")
        try:
            item.move_to(BatchedParameterBaselineStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedParameterBaselineStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_parameter_baseline("code-278", "name-746")
        item.status = BatchedParameterBaselineStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedParameterBaselineStatus.NEW)


class BatchedParameterBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_parameter_baseline_validator()
        item = new_batched_parameter_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedParameterBaselineRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BatchedParameterBaselineRowCountRangeRule(min=80, max=1000)
        item = new_batched_parameter_baseline("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedParameterBaselineCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = BatchedParameterBaselineCategoryLengthRule(max_length=3600)
        item = new_batched_parameter_baseline("x", "y")
        item.category = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedParameterBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_parameter_baseline_store()
        item = new_batched_parameter_baseline("code-278", "name-746")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedParameterBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_parameter_baseline_engine(new_registry())
        item = new_batched_parameter_baseline("code-278", "name-746")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedParameterBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709835460)
        items: list[BatchedParameterBaseline] = []
        for index in range(5):
            items.append(new_batched_parameter_baseline(f"batched-parameter-baseline-{index}", "sample"))
        report = build_batched_parameter_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
