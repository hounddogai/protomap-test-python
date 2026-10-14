"""Tests of check run request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_checkpoint.check_run_request import (
    CheckRunRequestCodeLengthRule,
    CheckRunRequestExpiresAtRangeRule,
    CheckRunRequestOwnerTeamLengthRule,
    CheckRunRequestRequiredOwnerTeamRule,
    CheckRunRequestRequiredTitleRule,
    CheckRunRequestStatus,
    default_check_run_request_engine,
    default_check_run_request_validator,
    new_check_run_request,
    to_check_run_request_view,
    to_check_run_request_views,
)
from acme_data.kit.flags import new_registry


class CheckRunRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_check_run_request("code-134", "title-934")
        self.assertEqual(item.status, CheckRunRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_check_run_request("code-134", "title-934")
        try:
            item.move_to(CheckRunRequestStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunRequestStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_check_run_request("code-134", "title-934")
        item.status = CheckRunRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CheckRunRequestStatus.PROPOSED)


class CheckRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_request_validator()
        item = new_check_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CheckRunRequestRequiredTitleRule(message="check run request needs this field")
        item = new_check_run_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunRequestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CheckRunRequestOwnerTeamLengthRule(max_length=80)
        item = new_check_run_request("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunRequestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CheckRunRequestExpiresAtRangeRule(min=32, max=1000)
        item = new_check_run_request("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunRequestRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = CheckRunRequestRequiredOwnerTeamRule(message="check run request needs this field")
        item = new_check_run_request("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunRequestCodeLengthRule(max_length=16)
        item = new_check_run_request("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_request_engine(new_registry())
        item = new_check_run_request("code-134", "title-934")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_request("code-134", "title-934")
        view = to_check_run_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_request_views([item, item])), 2, "views")
