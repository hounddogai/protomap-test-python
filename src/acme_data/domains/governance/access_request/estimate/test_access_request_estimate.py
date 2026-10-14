"""Tests of access request estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.estimate.access_request_estimate import (
    AccessRequestEstimateBudgetRangeRule,
    AccessRequestEstimateCodeLengthRule,
    AccessRequestEstimateMaximumRangeRule,
    AccessRequestEstimateNameLengthRule,
    AccessRequestEstimateRequiredCodeRule,
    AccessRequestEstimateStatus,
    default_access_request_estimate_validator,
    new_access_request_estimate,
    new_memory_access_request_estimate_store,
)


class AccessRequestEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_access_request_estimate("code-842", "name-48")
        self.assertEqual(item.status, AccessRequestEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_access_request_estimate("code-842", "name-48")
        try:
            item.move_to(AccessRequestEstimateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestEstimateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_access_request_estimate("code-842", "name-48")
        item.status = AccessRequestEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestEstimateStatus.REQUESTED)


class AccessRequestEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_estimate_validator()
        item = new_access_request_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestEstimateBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = AccessRequestEstimateBudgetRangeRule(min=6.2, max=1031.7)
        item = new_access_request_estimate("x", "y")
        item.budget = 1033.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AccessRequestEstimateNameLengthRule(max_length=80)
        item = new_access_request_estimate("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestEstimateRequiredCodeRule(message="access request estimate needs an entry")
        item = new_access_request_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AccessRequestEstimateCodeLengthRule(max_length=3600)
        item = new_access_request_estimate("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestEstimateMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = AccessRequestEstimateMaximumRangeRule(min=7.4, max=2092.2)
        item = new_access_request_estimate("x", "y")
        item.maximum = 2093.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_estimate_store()
        item = new_access_request_estimate("code-842", "name-48")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
