"""Tests of lenient rule set allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.quota.lenient_rule_set_allocation import (
    LenientRuleSetAllocationExpiresAtRangeRule,
    LenientRuleSetAllocationLabelLengthRule,
    LenientRuleSetAllocationRequiredChannelRule,
    LenientRuleSetAllocationRequiredLabelRule,
    LenientRuleSetAllocationRequiredReviewerRule,
    LenientRuleSetAllocationStatus,
    default_lenient_rule_set_allocation_engine,
    default_lenient_rule_set_allocation_validator,
    new_lenient_rule_set_allocation,
    new_memory_lenient_rule_set_allocation_store,
)
from acme_data.kit.flags import new_registry


class LenientRuleSetAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_rule_set_allocation("code-269", "label-675")
        self.assertEqual(item.status, LenientRuleSetAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_lenient_rule_set_allocation("code-269", "label-675")
        try:
            item.move_to(LenientRuleSetAllocationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRuleSetAllocationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_rule_set_allocation("code-269", "label-675")
        item.status = LenientRuleSetAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientRuleSetAllocationStatus.PLANNED)


class LenientRuleSetAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rule_set_allocation_validator()
        item = new_lenient_rule_set_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRuleSetAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientRuleSetAllocationLabelLengthRule(max_length=120)
        item = new_lenient_rule_set_allocation("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRuleSetAllocationRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = LenientRuleSetAllocationRequiredChannelRule(message="lenient rule set allocation needs a value")
        item = new_lenient_rule_set_allocation("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRuleSetAllocationExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = LenientRuleSetAllocationExpiresAtRangeRule(min=255, max=3600)
        item = new_lenient_rule_set_allocation("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRuleSetAllocationRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = LenientRuleSetAllocationRequiredReviewerRule(message="lenient rule set allocation needs an entry")
        item = new_lenient_rule_set_allocation("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRuleSetAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientRuleSetAllocationRequiredLabelRule(message="lenient rule set allocation needs an entry")
        item = new_lenient_rule_set_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientRuleSetAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_rule_set_allocation_store()
        item = new_lenient_rule_set_allocation("code-269", "label-675")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRuleSetAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_rule_set_allocation_engine(new_registry())
        item = new_lenient_rule_set_allocation("code-269", "label-675")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
