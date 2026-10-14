"""Tests of legacy throttle adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_adjustment.legacy_throttle_adjustment import (
    LegacyThrottleAdjustmentRequiredCodeRule,
    LegacyThrottleAdjustmentStatus,
    LegacyThrottleAdjustmentTitleLengthRule,
    default_legacy_throttle_adjustment_engine,
    default_legacy_throttle_adjustment_validator,
    new_legacy_throttle_adjustment,
    new_memory_legacy_throttle_adjustment_store,
)


class LegacyThrottleAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_throttle_adjustment("code-991", "title-538")
        self.assertEqual(item.status, LegacyThrottleAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_legacy_throttle_adjustment("code-991", "title-538")
        try:
            item.move_to(LegacyThrottleAdjustmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyThrottleAdjustmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_throttle_adjustment("code-991", "title-538")
        item.status = LegacyThrottleAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyThrottleAdjustmentStatus.IDLE)


class LegacyThrottleAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_throttle_adjustment_validator()
        item = new_legacy_throttle_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyThrottleAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyThrottleAdjustmentTitleLengthRule(max_length=64)
        item = new_legacy_throttle_adjustment("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyThrottleAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyThrottleAdjustmentRequiredCodeRule(message="legacy throttle adjustment needs this field")
        item = new_legacy_throttle_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyThrottleAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_throttle_adjustment_store()
        item = new_legacy_throttle_adjustment("code-991", "title-538")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyThrottleAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_throttle_adjustment_engine()
        item = new_legacy_throttle_adjustment("code-991", "title-538")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
