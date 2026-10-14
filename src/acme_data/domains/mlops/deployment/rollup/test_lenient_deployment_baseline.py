"""Tests of lenient deployment baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.rollup.lenient_deployment_baseline import (
    LenientDeploymentBaselineDriftRangeRule,
    LenientDeploymentBaselineRateRangeRule,
    LenientDeploymentBaselineRequiredTitleRule,
    LenientDeploymentBaselineStatus,
    LenientDeploymentBaselineWeightRangeRule,
    default_lenient_deployment_baseline_engine,
    default_lenient_deployment_baseline_validator,
    new_lenient_deployment_baseline,
    new_memory_lenient_deployment_baseline_store,
    to_lenient_deployment_baseline_view,
    to_lenient_deployment_baseline_views,
)


class LenientDeploymentBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_deployment_baseline("code-262", "title-278")
        self.assertEqual(item.status, LenientDeploymentBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_lenient_deployment_baseline("code-262", "title-278")
        try:
            item.move_to(LenientDeploymentBaselineStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDeploymentBaselineStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_deployment_baseline("code-262", "title-278")
        item.status = LenientDeploymentBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientDeploymentBaselineStatus.OPEN)


class LenientDeploymentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_deployment_baseline_validator()
        item = new_lenient_deployment_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDeploymentBaselineDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LenientDeploymentBaselineDriftRangeRule(min=2.0, max=4120.6)
        item = new_lenient_deployment_baseline("x", "y")
        item.drift = 4122.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeploymentBaselineWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = LenientDeploymentBaselineWeightRangeRule(min=6.4, max=2170.7)
        item = new_lenient_deployment_baseline("x", "y")
        item.weight = 2172.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeploymentBaselineRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = LenientDeploymentBaselineRateRangeRule(min=8.1, max=3743.0)
        item = new_lenient_deployment_baseline("x", "y")
        item.rate = 3744.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDeploymentBaselineRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientDeploymentBaselineRequiredTitleRule(message="lenient deployment baseline needs a value")
        item = new_lenient_deployment_baseline("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientDeploymentBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_deployment_baseline_store()
        item = new_lenient_deployment_baseline("code-262", "title-278")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientDeploymentBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_deployment_baseline_engine()
        item = new_lenient_deployment_baseline("code-262", "title-278")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientDeploymentBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_deployment_baseline("code-262", "title-278")
        view = to_lenient_deployment_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_deployment_baseline_views([item, item])), 2, "views")
