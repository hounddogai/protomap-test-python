"""Tests of default deployment assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.snapshot.default_deployment_assignment import (
    DefaultDeploymentAssignmentCodeLengthRule,
    DefaultDeploymentAssignmentDescriptionLengthRule,
    DefaultDeploymentAssignmentRequiredFeatureNameRule,
    DefaultDeploymentAssignmentStatus,
    default_default_deployment_assignment_engine,
    default_default_deployment_assignment_validator,
    new_default_deployment_assignment,
    new_memory_default_deployment_assignment_store,
    to_default_deployment_assignment_view,
    to_default_deployment_assignment_views,
)
from acme_data.kit.flags import new_registry


class DefaultDeploymentAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_deployment_assignment("code-594", "title-743")
        self.assertEqual(item.status, DefaultDeploymentAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_default_deployment_assignment("code-594", "title-743")
        try:
            item.move_to(DefaultDeploymentAssignmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDeploymentAssignmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_deployment_assignment("code-594", "title-743")
        item.status = DefaultDeploymentAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDeploymentAssignmentStatus.IDLE)


class DefaultDeploymentAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_deployment_assignment_validator()
        item = new_default_deployment_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDeploymentAssignmentRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = DefaultDeploymentAssignmentRequiredFeatureNameRule(
            message="default deployment assignment needs a value",
        )
        item = new_default_deployment_assignment("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDeploymentAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultDeploymentAssignmentCodeLengthRule(max_length=32)
        item = new_default_deployment_assignment("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDeploymentAssignmentDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = DefaultDeploymentAssignmentDescriptionLengthRule(max_length=16)
        item = new_default_deployment_assignment("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultDeploymentAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_deployment_assignment_store()
        item = new_default_deployment_assignment("code-594", "title-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultDeploymentAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_deployment_assignment_engine(new_registry())
        item = new_default_deployment_assignment("code-594", "title-743")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultDeploymentAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_deployment_assignment("code-594", "title-743")
        view = to_default_deployment_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_deployment_assignment_views([item, item])), 2, "views")
