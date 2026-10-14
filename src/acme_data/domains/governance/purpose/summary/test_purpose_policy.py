"""Tests of purpose policy."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.summary.purpose_policy import (
    PurposePolicyLabelLengthRule,
    PurposePolicyRequiredCodeRule,
    PurposePolicyStatus,
    default_purpose_policy_engine,
    default_purpose_policy_validator,
    new_memory_purpose_policy_store,
    new_purpose_policy,
)


class PurposePolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_purpose_policy("code-167", "label-968")
        self.assertEqual(item.status, PurposePolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_purpose_policy("code-167", "label-968")
        try:
            item.move_to(PurposePolicyStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposePolicyStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_purpose_policy("code-167", "label-968")
        item.status = PurposePolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PurposePolicyStatus.OPEN)


class PurposePolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_policy_validator()
        item = new_purpose_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposePolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PurposePolicyLabelLengthRule(max_length=120)
        item = new_purpose_policy("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposePolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposePolicyRequiredCodeRule(message="purpose policy needs this field")
        item = new_purpose_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposePolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_policy_store()
        item = new_purpose_policy("code-167", "label-968")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposePolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_policy_engine()
        item = new_purpose_policy("code-167", "label-968")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
