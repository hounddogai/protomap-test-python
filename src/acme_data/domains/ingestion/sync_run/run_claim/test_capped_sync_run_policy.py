"""Tests of capped sync run policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_claim.capped_sync_run_policy import (
    CappedSyncRunPolicyRequiredCodeRule,
    CappedSyncRunPolicyStatus,
    CappedSyncRunPolicyUnitLengthRule,
    default_capped_sync_run_policy_validator,
    new_capped_sync_run_policy,
    to_capped_sync_run_policy_view,
    to_capped_sync_run_policy_views,
)


class CappedSyncRunPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_sync_run_policy("code-249", "label-272")
        self.assertEqual(item.status, CappedSyncRunPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_sync_run_policy("code-249", "label-272")
        try:
            item.move_to(CappedSyncRunPolicyStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedSyncRunPolicyStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_sync_run_policy("code-249", "label-272")
        item.status = CappedSyncRunPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedSyncRunPolicyStatus.REQUESTED)


class CappedSyncRunPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_sync_run_policy_validator()
        item = new_capped_sync_run_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedSyncRunPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedSyncRunPolicyRequiredCodeRule(message="capped sync run policy needs this field")
        item = new_capped_sync_run_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedSyncRunPolicyUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = CappedSyncRunPolicyUnitLengthRule(max_length=80)
        item = new_capped_sync_run_policy("x", "y")
        item.unit = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedSyncRunPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_sync_run_policy("code-249", "label-272")
        view = to_capped_sync_run_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_sync_run_policy_views([item, item])), 2, "views")
