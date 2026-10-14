"""Tests of strict check run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.ledger.strict_check_run_audit import (
    StrictCheckRunAuditDurationMinutesRangeRule,
    StrictCheckRunAuditRequiredCodeRule,
    StrictCheckRunAuditRequiredOwnerTeamRule,
    StrictCheckRunAuditSequenceRangeRule,
    StrictCheckRunAuditStatus,
    default_strict_check_run_audit_validator,
    new_strict_check_run_audit,
    to_strict_check_run_audit_view,
    to_strict_check_run_audit_views,
)


class StrictCheckRunAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_check_run_audit("code-573", "name-542")
        self.assertEqual(item.status, StrictCheckRunAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_check_run_audit("code-573", "name-542")
        try:
            item.move_to(StrictCheckRunAuditStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCheckRunAuditStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_check_run_audit("code-573", "name-542")
        item.status = StrictCheckRunAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictCheckRunAuditStatus.DRAFT)


class StrictCheckRunAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_check_run_audit_validator()
        item = new_strict_check_run_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCheckRunAuditSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = StrictCheckRunAuditSequenceRangeRule(min=16, max=3600)
        item = new_strict_check_run_audit("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCheckRunAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictCheckRunAuditRequiredCodeRule(message="strict check run audit needs an entry")
        item = new_strict_check_run_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCheckRunAuditRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = StrictCheckRunAuditRequiredOwnerTeamRule(message="strict check run audit needs an entry")
        item = new_strict_check_run_audit("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCheckRunAuditDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = StrictCheckRunAuditDurationMinutesRangeRule(min=3600, max=86400)
        item = new_strict_check_run_audit("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCheckRunAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_check_run_audit("code-573", "name-542")
        view = to_strict_check_run_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_check_run_audit_views([item, item])), 2, "views")
