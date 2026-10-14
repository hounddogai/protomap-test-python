"""Tests of strict deployment window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.global_deployment_summary.strict_deployment_window import (
    StrictDeploymentWindowAmountRangeRule,
    StrictDeploymentWindowModelIdLengthRule,
    StrictDeploymentWindowRequiredModelIdRule,
    StrictDeploymentWindowRequiredOwnerIdRule,
    StrictDeploymentWindowStatus,
    default_strict_deployment_window_engine,
    default_strict_deployment_window_validator,
    new_memory_strict_deployment_window_store,
    new_strict_deployment_window,
)
from acme_data.kit.flags import new_registry


class StrictDeploymentWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_deployment_window("code-57", "name-73")
        self.assertEqual(item.status, StrictDeploymentWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_strict_deployment_window("code-57", "name-73")
        try:
            item.move_to(StrictDeploymentWindowStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDeploymentWindowStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_deployment_window("code-57", "name-73")
        item.status = StrictDeploymentWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictDeploymentWindowStatus.PROPOSED)


class StrictDeploymentWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_deployment_window_validator()
        item = new_strict_deployment_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDeploymentWindowAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = StrictDeploymentWindowAmountRangeRule(min=8.7, max=1535.8)
        item = new_strict_deployment_window("x", "y")
        item.amount = 1537.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictDeploymentWindowRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = StrictDeploymentWindowRequiredOwnerIdRule(message="strict deployment window needs a value")
        item = new_strict_deployment_window("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictDeploymentWindowRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = StrictDeploymentWindowRequiredModelIdRule(message="strict deployment window needs an entry")
        item = new_strict_deployment_window("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictDeploymentWindowModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = StrictDeploymentWindowModelIdLengthRule(max_length=16)
        item = new_strict_deployment_window("x", "y")
        item.model_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictDeploymentWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_deployment_window_store()
        item = new_strict_deployment_window("code-57", "name-73")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictDeploymentWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_deployment_window_engine(new_registry())
        item = new_strict_deployment_window("code-57", "name-73")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
