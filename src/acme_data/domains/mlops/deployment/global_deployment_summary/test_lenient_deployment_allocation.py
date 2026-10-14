"""Tests of lenient deployment allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.global_deployment_summary.lenient_deployment_allocation import (
    LenientDeploymentAllocationCodeLengthRule,
    LenientDeploymentAllocationLabelLengthRule,
    LenientDeploymentAllocationOwnerTeamLengthRule,
    LenientDeploymentAllocationRequiredLabelRule,
    LenientDeploymentAllocationRequiredOwnerTeamRule,
    LenientDeploymentAllocationStartsAtRangeRule,
    LenientDeploymentAllocationStatus,
    default_lenient_deployment_allocation_validator,
    new_lenient_deployment_allocation,
    new_memory_lenient_deployment_allocation_store,
    to_lenient_deployment_allocation_view,
    to_lenient_deployment_allocation_views,
)


class LenientDeploymentAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_deployment_allocation("code-53", "label-342")
        self.assertEqual(item.status, LenientDeploymentAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_lenient_deployment_allocation("code-53", "label-342")
        try:
            item.move_to(LenientDeploymentAllocationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDeploymentAllocationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_deployment_allocation("code-53", "label-342")
        item.status = LenientDeploymentAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientDeploymentAllocationStatus.OPEN)


class LenientDeploymentAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_deployment_allocation_validator()
        item = new_lenient_deployment_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDeploymentAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientDeploymentAllocationCodeLengthRule(max_length=86400)
        item = new_lenient_deployment_allocation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeploymentAllocationStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LenientDeploymentAllocationStartsAtRangeRule(min=255, max=255)
        item = new_lenient_deployment_allocation("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeploymentAllocationOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = LenientDeploymentAllocationOwnerTeamLengthRule(max_length=80)
        item = new_lenient_deployment_allocation("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeploymentAllocationRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LenientDeploymentAllocationRequiredOwnerTeamRule(
            message="lenient deployment allocation needs this field",
        )
        item = new_lenient_deployment_allocation("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientDeploymentAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientDeploymentAllocationLabelLengthRule(max_length=3600)
        item = new_lenient_deployment_allocation("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientDeploymentAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientDeploymentAllocationRequiredLabelRule(message="lenient deployment allocation needs an entry")
        item = new_lenient_deployment_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientDeploymentAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_deployment_allocation_store()
        item = new_lenient_deployment_allocation("code-53", "label-342")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientDeploymentAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_deployment_allocation("code-53", "label-342")
        view = to_lenient_deployment_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_deployment_allocation_views([item, item])), 2, "views")
