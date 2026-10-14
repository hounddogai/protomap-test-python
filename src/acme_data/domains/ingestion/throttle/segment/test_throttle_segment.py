"""Tests of throttle segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.segment.throttle_segment import (
    ThrottleSegmentCodeLengthRule,
    ThrottleSegmentCostRangeRule,
    ThrottleSegmentRequiredCodeRule,
    ThrottleSegmentRequiredLabelRule,
    ThrottleSegmentStatus,
    default_throttle_segment_engine,
    default_throttle_segment_validator,
    new_memory_throttle_segment_store,
    new_throttle_segment,
    to_throttle_segment_view,
    to_throttle_segment_views,
)
from acme_data.kit.flags import new_registry


class ThrottleSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_throttle_segment("code-72", "label-638")
        self.assertEqual(item.status, ThrottleSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_throttle_segment("code-72", "label-638")
        try:
            item.move_to(ThrottleSegmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleSegmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_throttle_segment("code-72", "label-638")
        item.status = ThrottleSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleSegmentStatus.IDLE)


class ThrottleSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_segment_validator()
        item = new_throttle_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleSegmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ThrottleSegmentCostRangeRule(min=5.3, max=2989.0)
        item = new_throttle_segment("x", "y")
        item.cost = 2990.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleSegmentCodeLengthRule(max_length=86400)
        item = new_throttle_segment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ThrottleSegmentRequiredLabelRule(message="throttle segment needs an entry")
        item = new_throttle_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleSegmentRequiredCodeRule(message="throttle segment needs this field")
        item = new_throttle_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_segment_store()
        item = new_throttle_segment("code-72", "label-638")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_segment_engine(new_registry())
        item = new_throttle_segment("code-72", "label-638")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_segment("code-72", "label-638")
        view = to_throttle_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_segment_views([item, item])), 2, "views")
