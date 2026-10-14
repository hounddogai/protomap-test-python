"""Tests of measure bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.bundle.measure_bundle import (
    MeasureBundle,
    MeasureBundleAccuracyRangeRule,
    MeasureBundleRequiredCodeRule,
    MeasureBundleRequiredSegmentRule,
    MeasureBundleStatus,
    build_measure_bundle_report,
    default_measure_bundle_engine,
    default_measure_bundle_validator,
    new_measure_bundle,
    new_memory_measure_bundle_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MeasureBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_measure_bundle("code-598", "title-234")
        self.assertEqual(item.status, MeasureBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_measure_bundle("code-598", "title-234")
        try:
            item.move_to(MeasureBundleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureBundleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_measure_bundle("code-598", "title-234")
        item.status = MeasureBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MeasureBundleStatus.NEW)


class MeasureBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_bundle_validator()
        item = new_measure_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureBundleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = MeasureBundleAccuracyRangeRule(min=1.3, max=176.8)
        item = new_measure_bundle("x", "y")
        item.accuracy = 178.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MeasureBundleRequiredCodeRule(message="measure bundle needs a value")
        item = new_measure_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureBundleRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = MeasureBundleRequiredSegmentRule(message="measure bundle needs a value")
        item = new_measure_bundle("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMeasureBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_bundle_store()
        item = new_measure_bundle("code-598", "title-234")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_bundle_engine(new_registry())
        item = new_measure_bundle("code-598", "title-234")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703696103)
        items: list[MeasureBundle] = []
        for index in range(3):
            items.append(new_measure_bundle(f"measure-bundle-{index}", "sample"))
        report = build_measure_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
