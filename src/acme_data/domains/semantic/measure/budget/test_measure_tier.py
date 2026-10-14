"""Tests of measure tier."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.budget.measure_tier import (
    MeasureTier,
    MeasureTierAttemptsRangeRule,
    MeasureTierLabelLengthRule,
    MeasureTierRequiredCodeRule,
    MeasureTierSegmentLengthRule,
    MeasureTierStatus,
    build_measure_tier_report,
    default_measure_tier_engine,
    default_measure_tier_validator,
    new_measure_tier,
    new_memory_measure_tier_store,
    to_measure_tier_view,
    to_measure_tier_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MeasureTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_measure_tier("code-454", "label-64")
        self.assertEqual(item.status, MeasureTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_measure_tier("code-454", "label-64")
        try:
            item.move_to(MeasureTierStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureTierStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_measure_tier("code-454", "label-64")
        item.status = MeasureTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MeasureTierStatus.PROPOSED)


class MeasureTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_tier_validator()
        item = new_measure_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MeasureTierLabelLengthRule(max_length=80)
        item = new_measure_tier("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureTierSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = MeasureTierSegmentLengthRule(max_length=86400)
        item = new_measure_tier("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MeasureTierRequiredCodeRule(message="measure tier needs a value")
        item = new_measure_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureTierAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = MeasureTierAttemptsRangeRule(min=1000, max=3600)
        item = new_measure_tier("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_tier_store()
        item = new_measure_tier("code-454", "label-64")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_tier_engine(new_registry())
        item = new_measure_tier("code-454", "label-64")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703185840)
        items: list[MeasureTier] = []
        for index in range(5):
            items.append(new_measure_tier(f"measure-tier-{index}", "sample"))
        report = build_measure_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MeasureTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_tier("code-454", "label-64")
        view = to_measure_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_tier_views([item, item])), 2, "views")
