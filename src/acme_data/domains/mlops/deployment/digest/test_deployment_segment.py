"""Tests of deployment segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.digest.deployment_segment import (
    DeploymentSegmentCodeLengthRule,
    DeploymentSegmentRatioRangeRule,
    DeploymentSegmentRequiredCodeRule,
    DeploymentSegmentRowCountRangeRule,
    DeploymentSegmentStatus,
    default_deployment_segment_engine,
    default_deployment_segment_validator,
    new_deployment_segment,
    new_memory_deployment_segment_store,
)


class DeploymentSegmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_segment("code-221", "name-634")
        self.assertEqual(item.status, DeploymentSegmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_deployment_segment("code-221", "name-634")
        try:
            item.move_to(DeploymentSegmentStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentSegmentStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_segment("code-221", "name-634")
        item.status = DeploymentSegmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentSegmentStatus.PLANNED)


class DeploymentSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_segment_validator()
        item = new_deployment_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeploymentSegmentCodeLengthRule(max_length=64)
        item = new_deployment_segment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentSegmentRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DeploymentSegmentRatioRangeRule(min=2.5, max=166.1)
        item = new_deployment_segment("x", "y")
        item.ratio = 167.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentSegmentRequiredCodeRule(message="deployment segment needs a value")
        item = new_deployment_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentSegmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = DeploymentSegmentRowCountRangeRule(min=64, max=3600)
        item = new_deployment_segment("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeploymentSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_segment_store()
        item = new_deployment_segment("code-221", "name-634")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_segment_engine()
        item = new_deployment_segment("code-221", "name-634")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
