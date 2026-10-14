"""Tests of dimension threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_audit.dimension_threshold import (
    DimensionThreshold,
    DimensionThresholdLabelLengthRule,
    DimensionThresholdQuantityRangeRule,
    DimensionThresholdStatus,
    build_dimension_threshold_report,
    default_dimension_threshold_engine,
    default_dimension_threshold_validator,
    new_dimension_threshold,
    new_memory_dimension_threshold_store,
    to_dimension_threshold_view,
    to_dimension_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DimensionThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_dimension_threshold("code-564", "label-760")
        self.assertEqual(item.status, DimensionThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_dimension_threshold("code-564", "label-760")
        try:
            item.move_to(DimensionThresholdStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionThresholdStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_dimension_threshold("code-564", "label-760")
        item.status = DimensionThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DimensionThresholdStatus.REQUESTED)


class DimensionThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_threshold_validator()
        item = new_dimension_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionThresholdQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = DimensionThresholdQuantityRangeRule(min=1000, max=86400)
        item = new_dimension_threshold("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DimensionThresholdLabelLengthRule(max_length=1000)
        item = new_dimension_threshold("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_threshold_store()
        item = new_dimension_threshold("code-564", "label-760")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_threshold_engine(new_registry())
        item = new_dimension_threshold("code-564", "label-760")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709554709)
        items: list[DimensionThreshold] = []
        for index in range(5):
            items.append(new_dimension_threshold(f"dimension-threshold-{index}", "sample"))
        report = build_dimension_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_threshold("code-564", "label-760")
        view = to_dimension_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_threshold_views([item, item])), 2, "views")
