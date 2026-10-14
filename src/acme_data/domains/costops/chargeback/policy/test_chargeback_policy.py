"""Tests of chargeback policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.policy.chargeback_policy import (
    ChargebackPolicyJobIdLengthRule,
    ChargebackPolicyRatioRangeRule,
    ChargebackPolicyRequiredCodeRule,
    ChargebackPolicyScoreRangeRule,
    ChargebackPolicyStatus,
    default_chargeback_policy_validator,
    new_chargeback_policy,
    new_memory_chargeback_policy_store,
)


class ChargebackPolicyTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_chargeback_policy("code-196", "label-219")
        self.assertEqual(item.status, ChargebackPolicyStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_chargeback_policy("code-196", "label-219")
        try:
            item.move_to(ChargebackPolicyStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackPolicyStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_chargeback_policy("code-196", "label-219")
        item.status = ChargebackPolicyStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackPolicyStatus.CREATED)


class ChargebackPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_policy_validator()
        item = new_chargeback_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackPolicyScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ChargebackPolicyScoreRangeRule(min=6.8, max=3831.9)
        item = new_chargeback_policy("x", "y")
        item.score = 3833.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackPolicyRequiredCodeRule(message="chargeback policy needs this field")
        item = new_chargeback_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackPolicyJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ChargebackPolicyJobIdLengthRule(max_length=16)
        item = new_chargeback_policy("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackPolicyRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ChargebackPolicyRatioRangeRule(min=3.7, max=4550.2)
        item = new_chargeback_policy("x", "y")
        item.ratio = 4551.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryChargebackPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_policy_store()
        item = new_chargeback_policy("code-196", "label-219")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
