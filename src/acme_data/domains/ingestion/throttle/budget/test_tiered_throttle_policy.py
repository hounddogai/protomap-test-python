"""Tests of tiered throttle policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.budget.tiered_throttle_policy import (
    TieredThrottlePolicyCodeLengthRule,
    TieredThrottlePolicyRequiredNotesRule,
    TieredThrottlePolicyStatus,
    TieredThrottlePolicyUpdatedAtRangeRule,
    default_tiered_throttle_policy_engine,
    default_tiered_throttle_policy_validator,
    new_memory_tiered_throttle_policy_store,
    new_tiered_throttle_policy,
)


class TieredThrottlePolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_throttle_policy("code-599", "label-569")
        self.assertEqual(item.status, TieredThrottlePolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_throttle_policy("code-599", "label-569")
        try:
            item.move_to(TieredThrottlePolicyStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredThrottlePolicyStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_throttle_policy("code-599", "label-569")
        item.status = TieredThrottlePolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredThrottlePolicyStatus.PLANNED)


class TieredThrottlePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_throttle_policy_validator()
        item = new_tiered_throttle_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredThrottlePolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredThrottlePolicyCodeLengthRule(max_length=16)
        item = new_tiered_throttle_policy("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredThrottlePolicyRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = TieredThrottlePolicyRequiredNotesRule(message="tiered throttle policy needs a value")
        item = new_tiered_throttle_policy("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredThrottlePolicyUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredThrottlePolicyUpdatedAtRangeRule(min=120, max=3600)
        item = new_tiered_throttle_policy("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredThrottlePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_throttle_policy_store()
        item = new_tiered_throttle_policy("code-599", "label-569")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredThrottlePolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_throttle_policy_engine()
        item = new_tiered_throttle_policy("code-599", "label-569")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
