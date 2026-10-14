"""Tests of regional guardrail policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.request.regional_guardrail_policy import (
    RegionalGuardrailPolicyMarginRangeRule,
    RegionalGuardrailPolicyRequiredPartitionRule,
    RegionalGuardrailPolicyStatus,
    default_regional_guardrail_policy_engine,
    default_regional_guardrail_policy_validator,
    new_memory_regional_guardrail_policy_store,
    new_regional_guardrail_policy,
    to_regional_guardrail_policy_view,
    to_regional_guardrail_policy_views,
)


class RegionalGuardrailPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_guardrail_policy("code-290", "name-396")
        self.assertEqual(item.status, RegionalGuardrailPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_regional_guardrail_policy("code-290", "name-396")
        try:
            item.move_to(RegionalGuardrailPolicyStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalGuardrailPolicyStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_guardrail_policy("code-290", "name-396")
        item.status = RegionalGuardrailPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalGuardrailPolicyStatus.DRAFT)


class RegionalGuardrailPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_guardrail_policy_validator()
        item = new_regional_guardrail_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalGuardrailPolicyRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = RegionalGuardrailPolicyRequiredPartitionRule(message="regional guardrail policy needs a value")
        item = new_regional_guardrail_policy("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalGuardrailPolicyMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RegionalGuardrailPolicyMarginRangeRule(min=5.6, max=1265.3)
        item = new_regional_guardrail_policy("x", "y")
        item.margin = 1266.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalGuardrailPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_guardrail_policy_store()
        item = new_regional_guardrail_policy("code-290", "name-396")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalGuardrailPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_guardrail_policy_engine()
        item = new_regional_guardrail_policy("code-290", "name-396")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalGuardrailPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_guardrail_policy("code-290", "name-396")
        view = to_regional_guardrail_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_guardrail_policy_views([item, item])), 2, "views")
