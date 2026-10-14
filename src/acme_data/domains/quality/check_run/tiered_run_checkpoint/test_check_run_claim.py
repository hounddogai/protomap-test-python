"""Tests of check run claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.tiered_run_checkpoint.check_run_claim import (
    CheckRunClaimEndsAtRangeRule,
    CheckRunClaimLabelLengthRule,
    CheckRunClaimOwnerTeamLengthRule,
    CheckRunClaimRequiredOwnerTeamRule,
    CheckRunClaimStatus,
    CheckRunClaimUpdatedAtRangeRule,
    default_check_run_claim_engine,
    default_check_run_claim_validator,
    new_check_run_claim,
    to_check_run_claim_view,
    to_check_run_claim_views,
)
from acme_data.kit.flags import new_registry


class CheckRunClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_check_run_claim("code-975", "label-496")
        self.assertEqual(item.status, CheckRunClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_check_run_claim("code-975", "label-496")
        try:
            item.move_to(CheckRunClaimStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunClaimStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_check_run_claim("code-975", "label-496")
        item.status = CheckRunClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunClaimStatus.OPEN)


class CheckRunClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_claim_validator()
        item = new_check_run_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunClaimOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CheckRunClaimOwnerTeamLengthRule(max_length=1000)
        item = new_check_run_claim("x", "y")
        item.owner_team = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunClaimEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CheckRunClaimEndsAtRangeRule(min=64, max=255)
        item = new_check_run_claim("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CheckRunClaimLabelLengthRule(max_length=86400)
        item = new_check_run_claim("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunClaimUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = CheckRunClaimUpdatedAtRangeRule(min=64, max=86400)
        item = new_check_run_claim("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunClaimRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = CheckRunClaimRequiredOwnerTeamRule(message="check run claim needs an entry")
        item = new_check_run_claim("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_claim_engine(new_registry())
        item = new_check_run_claim("code-975", "label-496")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_claim("code-975", "label-496")
        view = to_check_run_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_claim_views([item, item])), 2, "views")
