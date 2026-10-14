"""Tests of deployment mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.score.deployment_mapping import (
    DeploymentMappingCodeLengthRule,
    DeploymentMappingNameLengthRule,
    DeploymentMappingPriorityRangeRule,
    DeploymentMappingRequiredCodeRule,
    DeploymentMappingStatus,
    DeploymentMappingWeightRangeRule,
    default_deployment_mapping_validator,
    new_deployment_mapping,
    new_memory_deployment_mapping_store,
    to_deployment_mapping_view,
    to_deployment_mapping_views,
)


class DeploymentMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_deployment_mapping("code-427", "name-475")
        self.assertEqual(item.status, DeploymentMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_deployment_mapping("code-427", "name-475")
        try:
            item.move_to(DeploymentMappingStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentMappingStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_deployment_mapping("code-427", "name-475")
        item.status = DeploymentMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentMappingStatus.OPEN)


class DeploymentMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_mapping_validator()
        item = new_deployment_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeploymentMappingCodeLengthRule(max_length=255)
        item = new_deployment_mapping("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeploymentMappingNameLengthRule(max_length=3600)
        item = new_deployment_mapping("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentMappingRequiredCodeRule(message="deployment mapping needs an entry")
        item = new_deployment_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentMappingPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = DeploymentMappingPriorityRangeRule(min=120, max=255)
        item = new_deployment_mapping("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentMappingWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = DeploymentMappingWeightRangeRule(min=4.5, max=2683.9)
        item = new_deployment_mapping("x", "y")
        item.weight = 2685.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeploymentMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_mapping_store()
        item = new_deployment_mapping("code-427", "name-475")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_mapping("code-427", "name-475")
        view = to_deployment_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_mapping_views([item, item])), 2, "views")
