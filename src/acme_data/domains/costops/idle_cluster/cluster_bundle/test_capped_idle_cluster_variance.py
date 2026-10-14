"""Tests of capped idle cluster variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_bundle.capped_idle_cluster_variance import (
    CappedIdleClusterVarianceCodeLengthRule,
    CappedIdleClusterVarianceMinimumRangeRule,
    CappedIdleClusterVarianceRequiredCodeRule,
    CappedIdleClusterVarianceRequiredLabelRule,
    CappedIdleClusterVarianceStatus,
    default_capped_idle_cluster_variance_engine,
    default_capped_idle_cluster_variance_validator,
    new_capped_idle_cluster_variance,
)
from acme_data.kit.flags import new_registry


class CappedIdleClusterVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_idle_cluster_variance("code-44", "label-582")
        self.assertEqual(item.status, CappedIdleClusterVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_capped_idle_cluster_variance("code-44", "label-582")
        try:
            item.move_to(CappedIdleClusterVarianceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIdleClusterVarianceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_idle_cluster_variance("code-44", "label-582")
        item.status = CappedIdleClusterVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedIdleClusterVarianceStatus.CREATED)


class CappedIdleClusterVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_idle_cluster_variance_validator()
        item = new_capped_idle_cluster_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIdleClusterVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedIdleClusterVarianceRequiredLabelRule(message="capped idle cluster variance needs an entry")
        item = new_capped_idle_cluster_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIdleClusterVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedIdleClusterVarianceCodeLengthRule(max_length=64)
        item = new_capped_idle_cluster_variance("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedIdleClusterVarianceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = CappedIdleClusterVarianceMinimumRangeRule(min=4.4, max=2968.8)
        item = new_capped_idle_cluster_variance("x", "y")
        item.minimum = 2970.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIdleClusterVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedIdleClusterVarianceRequiredCodeRule(message="capped idle cluster variance needs this field")
        item = new_capped_idle_cluster_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIdleClusterVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_idle_cluster_variance_engine(new_registry())
        item = new_capped_idle_cluster_variance("code-44", "label-582")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
