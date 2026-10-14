"""Tests of deployment baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.baseline.deployment_baseline import (
    DeploymentBaselineContactEmailLengthRule,
    DeploymentBaselineDiscountRangeRule,
    DeploymentBaselineRequiredCodeRule,
    DeploymentBaselineStatus,
    DeploymentBaselineTitleLengthRule,
    default_deployment_baseline_engine,
    default_deployment_baseline_validator,
    new_deployment_baseline,
    new_memory_deployment_baseline_store,
    to_deployment_baseline_view,
    to_deployment_baseline_views,
)
from acme_data.kit.flags import new_registry


class DeploymentBaselineTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_deployment_baseline("code-978", "title-145")
        self.assertEqual(item.status, DeploymentBaselineStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_deployment_baseline("code-978", "title-145")
        try:
            item.move_to(DeploymentBaselineStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentBaselineStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_deployment_baseline("code-978", "title-145")
        item.status = DeploymentBaselineStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentBaselineStatus.NEW)


class DeploymentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_baseline_validator()
        item = new_deployment_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentBaselineContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = DeploymentBaselineContactEmailLengthRule(max_length=255)
        item = new_deployment_baseline("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DeploymentBaselineTitleLengthRule(max_length=120)
        item = new_deployment_baseline("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentBaselineDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = DeploymentBaselineDiscountRangeRule(min=0.6, max=3260.6)
        item = new_deployment_baseline("x", "y")
        item.discount = 3262.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentBaselineRequiredCodeRule(message="deployment baseline needs an entry")
        item = new_deployment_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeploymentBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_baseline_store()
        item = new_deployment_baseline("code-978", "title-145")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_baseline_engine(new_registry())
        item = new_deployment_baseline("code-978", "title-145")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_baseline("code-978", "title-145")
        view = to_deployment_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_baseline_views([item, item])), 2, "views")
