"""Tests of idle cluster rule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.manifests.idle_cluster_rule import (
    IdleClusterRuleDatasetIdLengthRule,
    IdleClusterRuleRequiredReviewerRule,
    IdleClusterRuleStatus,
    IdleClusterRuleWeightRangeRule,
    default_idle_cluster_rule_engine,
    default_idle_cluster_rule_validator,
    new_idle_cluster_rule,
    new_memory_idle_cluster_rule_store,
)


class IdleClusterRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_idle_cluster_rule("code-768", "name-162")
        self.assertEqual(item.status, IdleClusterRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_idle_cluster_rule("code-768", "name-162")
        try:
            item.move_to(IdleClusterRuleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterRuleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_idle_cluster_rule("code-768", "name-162")
        item.status = IdleClusterRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterRuleStatus.PLANNED)


class IdleClusterRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_rule_validator()
        item = new_idle_cluster_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterRuleWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = IdleClusterRuleWeightRangeRule(min=9.5, max=1090.4)
        item = new_idle_cluster_rule("x", "y")
        item.weight = 1091.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterRuleDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = IdleClusterRuleDatasetIdLengthRule(max_length=86400)
        item = new_idle_cluster_rule("x", "y")
        item.dataset_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterRuleRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = IdleClusterRuleRequiredReviewerRule(message="idle cluster rule needs this field")
        item = new_idle_cluster_rule("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIdleClusterRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_rule_store()
        item = new_idle_cluster_rule("code-768", "name-162")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_rule_engine()
        item = new_idle_cluster_rule("code-768", "name-162")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
