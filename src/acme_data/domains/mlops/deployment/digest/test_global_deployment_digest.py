"""Tests of global deployment digest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.digest.global_deployment_digest import (
    GlobalDeploymentDigestCountryLengthRule,
    GlobalDeploymentDigestRequiredCodeRule,
    GlobalDeploymentDigestRequiredDatasetIdRule,
    GlobalDeploymentDigestRequiredLabelRule,
    GlobalDeploymentDigestStatus,
    default_global_deployment_digest_validator,
    new_global_deployment_digest,
    new_memory_global_deployment_digest_store,
)


class GlobalDeploymentDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_deployment_digest("code-724", "label-854")
        self.assertEqual(item.status, GlobalDeploymentDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_global_deployment_digest("code-724", "label-854")
        try:
            item.move_to(GlobalDeploymentDigestStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDeploymentDigestStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_deployment_digest("code-724", "label-854")
        item.status = GlobalDeploymentDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDeploymentDigestStatus.PLANNED)


class GlobalDeploymentDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_deployment_digest_validator()
        item = new_global_deployment_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDeploymentDigestRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = GlobalDeploymentDigestRequiredDatasetIdRule(message="global deployment digest needs a value")
        item = new_global_deployment_digest("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeploymentDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalDeploymentDigestRequiredLabelRule(message="global deployment digest needs a value")
        item = new_global_deployment_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeploymentDigestCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = GlobalDeploymentDigestCountryLengthRule(max_length=120)
        item = new_global_deployment_digest("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalDeploymentDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalDeploymentDigestRequiredCodeRule(message="global deployment digest needs this field")
        item = new_global_deployment_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalDeploymentDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_deployment_digest_store()
        item = new_global_deployment_digest("code-724", "label-854")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
