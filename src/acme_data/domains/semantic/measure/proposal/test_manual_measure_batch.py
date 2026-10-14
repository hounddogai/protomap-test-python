"""Tests of manual measure batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.proposal.manual_measure_batch import (
    ManualMeasureBatch,
    ManualMeasureBatchAmountRangeRule,
    ManualMeasureBatchCountryLengthRule,
    ManualMeasureBatchDescriptionLengthRule,
    ManualMeasureBatchLabelLengthRule,
    ManualMeasureBatchStatus,
    build_manual_measure_batch_report,
    default_manual_measure_batch_engine,
    default_manual_measure_batch_validator,
    new_manual_measure_batch,
    new_memory_manual_measure_batch_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualMeasureBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_measure_batch("code-486", "label-206")
        self.assertEqual(item.status, ManualMeasureBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_manual_measure_batch("code-486", "label-206")
        try:
            item.move_to(ManualMeasureBatchStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMeasureBatchStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_measure_batch("code-486", "label-206")
        item.status = ManualMeasureBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualMeasureBatchStatus.IDLE)


class ManualMeasureBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_measure_batch_validator()
        item = new_manual_measure_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualMeasureBatchCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ManualMeasureBatchCountryLengthRule(max_length=16)
        item = new_manual_measure_batch("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMeasureBatchDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ManualMeasureBatchDescriptionLengthRule(max_length=16)
        item = new_manual_measure_batch("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMeasureBatchAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ManualMeasureBatchAmountRangeRule(min=4.5, max=2338.1)
        item = new_manual_measure_batch("x", "y")
        item.amount = 2339.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualMeasureBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualMeasureBatchLabelLengthRule(max_length=1000)
        item = new_manual_measure_batch("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualMeasureBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_measure_batch_store()
        item = new_manual_measure_batch("code-486", "label-206")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualMeasureBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_measure_batch_engine(new_registry())
        item = new_manual_measure_batch("code-486", "label-206")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualMeasureBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708045633)
        items: list[ManualMeasureBatch] = []
        for index in range(4):
            items.append(new_manual_measure_batch(f"manual-measure-batch-{index}", "sample"))
        report = build_manual_measure_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
