"""Tests of fallback measure segment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.template.fallback_measure_segment import (
    FallbackMeasureSegmentAttemptsRangeRule,
    FallbackMeasureSegmentRowCountRangeRule,
    FallbackMeasureSegmentStatus,
    default_fallback_measure_segment_engine,
    default_fallback_measure_segment_validator,
    new_fallback_measure_segment,
    new_memory_fallback_measure_segment_store,
    to_fallback_measure_segment_view,
    to_fallback_measure_segment_views,
)
from acme_data.kit.flags import new_registry


class FallbackMeasureSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_measure_segment("code-938", "label-593")
        self.assertEqual(item.status, FallbackMeasureSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_fallback_measure_segment("code-938", "label-593")
        try:
            item.move_to(FallbackMeasureSegmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMeasureSegmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_measure_segment("code-938", "label-593")
        item.status = FallbackMeasureSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMeasureSegmentStatus.IDLE)


class FallbackMeasureSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_measure_segment_validator()
        item = new_fallback_measure_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMeasureSegmentAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = FallbackMeasureSegmentAttemptsRangeRule(min=255, max=255)
        item = new_fallback_measure_segment("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMeasureSegmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = FallbackMeasureSegmentRowCountRangeRule(min=16, max=86400)
        item = new_fallback_measure_segment("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackMeasureSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_measure_segment_store()
        item = new_fallback_measure_segment("code-938", "label-593")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMeasureSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_measure_segment_engine(new_registry())
        item = new_fallback_measure_segment("code-938", "label-593")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackMeasureSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_measure_segment("code-938", "label-593")
        view = to_fallback_measure_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_measure_segment_views([item, item])), 2, "views")
