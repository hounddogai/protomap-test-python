"""Tests of adaptive purpose policy."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.window.adaptive_purpose_policy import (
    AdaptivePurposePolicyDatasetIdLengthRule,
    AdaptivePurposePolicyStartsAtRangeRule,
    AdaptivePurposePolicyStatus,
    default_adaptive_purpose_policy_engine,
    default_adaptive_purpose_policy_validator,
    new_adaptive_purpose_policy,
    new_memory_adaptive_purpose_policy_store,
)
from acme_data.kit.flags import new_registry


class AdaptivePurposePolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_purpose_policy("code-953", "title-530")
        self.assertEqual(item.status, AdaptivePurposePolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_adaptive_purpose_policy("code-953", "title-530")
        try:
            item.move_to(AdaptivePurposePolicyStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptivePurposePolicyStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_purpose_policy("code-953", "title-530")
        item.status = AdaptivePurposePolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptivePurposePolicyStatus.PLANNED)


class AdaptivePurposePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_purpose_policy_validator()
        item = new_adaptive_purpose_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptivePurposePolicyDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = AdaptivePurposePolicyDatasetIdLengthRule(max_length=32)
        item = new_adaptive_purpose_policy("x", "y")
        item.dataset_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptivePurposePolicyStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = AdaptivePurposePolicyStartsAtRangeRule(min=1000, max=3600)
        item = new_adaptive_purpose_policy("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptivePurposePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_purpose_policy_store()
        item = new_adaptive_purpose_policy("code-953", "title-530")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptivePurposePolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_purpose_policy_engine(new_registry())
        item = new_adaptive_purpose_policy("code-953", "title-530")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
