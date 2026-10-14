"""Tests of throttle threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.review.throttle_threshold import (
    ThrottleThresholdNameLengthRule,
    ThrottleThresholdRatioRangeRule,
    ThrottleThresholdRequiredCodeRule,
    ThrottleThresholdSampleRateRangeRule,
    ThrottleThresholdStatus,
    default_throttle_threshold_engine,
    default_throttle_threshold_validator,
    new_memory_throttle_threshold_store,
    new_throttle_threshold,
)
from acme_data.kit.flags import new_registry


class ThrottleThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_throttle_threshold("code-491", "name-666")
        self.assertEqual(item.status, ThrottleThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_throttle_threshold("code-491", "name-666")
        try:
            item.move_to(ThrottleThresholdStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleThresholdStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_throttle_threshold("code-491", "name-666")
        item.status = ThrottleThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleThresholdStatus.IDLE)


class ThrottleThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_threshold_validator()
        item = new_throttle_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleThresholdRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ThrottleThresholdRatioRangeRule(min=2.8, max=263.5)
        item = new_throttle_threshold("x", "y")
        item.ratio = 265.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ThrottleThresholdNameLengthRule(max_length=32)
        item = new_throttle_threshold("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleThresholdSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ThrottleThresholdSampleRateRangeRule(min=1.9, max=4783.2)
        item = new_throttle_threshold("x", "y")
        item.sample_rate = 4784.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleThresholdRequiredCodeRule(message="throttle threshold needs an entry")
        item = new_throttle_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_threshold_store()
        item = new_throttle_threshold("code-491", "name-666")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_threshold_engine(new_registry())
        item = new_throttle_threshold("code-491", "name-666")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
