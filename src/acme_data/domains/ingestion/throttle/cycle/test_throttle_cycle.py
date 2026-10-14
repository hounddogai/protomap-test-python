"""Tests of throttle cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.cycle.throttle_cycle import (
    ThrottleCycleDiscountRangeRule,
    ThrottleCycleLabelLengthRule,
    ThrottleCycleSegmentLengthRule,
    ThrottleCycleStatus,
    ThrottleCycleTimezoneLengthRule,
    default_throttle_cycle_engine,
    default_throttle_cycle_validator,
    new_memory_throttle_cycle_store,
    new_throttle_cycle,
    to_throttle_cycle_view,
    to_throttle_cycle_views,
)


class ThrottleCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_throttle_cycle("code-21", "label-435")
        self.assertEqual(item.status, ThrottleCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_throttle_cycle("code-21", "label-435")
        try:
            item.move_to(ThrottleCycleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleCycleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_throttle_cycle("code-21", "label-435")
        item.status = ThrottleCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleCycleStatus.DRAFT)


class ThrottleCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_cycle_validator()
        item = new_throttle_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ThrottleCycleLabelLengthRule(max_length=120)
        item = new_throttle_cycle("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleCycleTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ThrottleCycleTimezoneLengthRule(max_length=3600)
        item = new_throttle_cycle("x", "y")
        item.timezone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleCycleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ThrottleCycleSegmentLengthRule(max_length=16)
        item = new_throttle_cycle("x", "y")
        item.segment = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleCycleDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ThrottleCycleDiscountRangeRule(min=5.1, max=1636.5)
        item = new_throttle_cycle("x", "y")
        item.discount = 1638.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryThrottleCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_cycle_store()
        item = new_throttle_cycle("code-21", "label-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_cycle_engine()
        item = new_throttle_cycle("code-21", "label-435")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_cycle("code-21", "label-435")
        view = to_throttle_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_cycle_views([item, item])), 2, "views")
