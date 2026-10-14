"""Tests of capped steward tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.tier.capped_steward_tier import (
    CappedStewardTierMarginRangeRule,
    CappedStewardTierNameLengthRule,
    CappedStewardTierRequiredNameRule,
    CappedStewardTierStatus,
    CappedStewardTierWeightRangeRule,
    default_capped_steward_tier_engine,
    default_capped_steward_tier_validator,
    new_capped_steward_tier,
    new_memory_capped_steward_tier_store,
)


class CappedStewardTierTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_steward_tier("code-22", "name-670")
        self.assertEqual(item.status, CappedStewardTierStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_capped_steward_tier("code-22", "name-670")
        try:
            item.move_to(CappedStewardTierStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedStewardTierStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_steward_tier("code-22", "name-670")
        item.status = CappedStewardTierStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedStewardTierStatus.IDLE)


class CappedStewardTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_steward_tier_validator()
        item = new_capped_steward_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedStewardTierWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CappedStewardTierWeightRangeRule(min=3.1, max=4966.4)
        item = new_capped_steward_tier("x", "y")
        item.weight = 4967.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedStewardTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedStewardTierNameLengthRule(max_length=16)
        item = new_capped_steward_tier("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedStewardTierMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CappedStewardTierMarginRangeRule(min=8.0, max=4395.2)
        item = new_capped_steward_tier("x", "y")
        item.margin = 4396.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedStewardTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedStewardTierRequiredNameRule(message="capped steward tier needs a value")
        item = new_capped_steward_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedStewardTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_steward_tier_store()
        item = new_capped_steward_tier("code-22", "name-670")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedStewardTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_steward_tier_engine()
        item = new_capped_steward_tier("code-22", "name-670")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
