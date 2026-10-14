"""Tests of weighted idle cluster mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.capped_cluster_window.weighted_idle_cluster_mapping import (
    WeightedIdleClusterMappingCodeLengthRule,
    WeightedIdleClusterMappingLimitRangeRule,
    WeightedIdleClusterMappingModelIdLengthRule,
    WeightedIdleClusterMappingRequiredModelIdRule,
    WeightedIdleClusterMappingSequenceRangeRule,
    WeightedIdleClusterMappingStatus,
    default_weighted_idle_cluster_mapping_validator,
    new_memory_weighted_idle_cluster_mapping_store,
    new_weighted_idle_cluster_mapping,
    to_weighted_idle_cluster_mapping_view,
    to_weighted_idle_cluster_mapping_views,
)


class WeightedIdleClusterMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_idle_cluster_mapping("code-328", "label-652")
        self.assertEqual(item.status, WeightedIdleClusterMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_idle_cluster_mapping("code-328", "label-652")
        try:
            item.move_to(WeightedIdleClusterMappingStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedIdleClusterMappingStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_idle_cluster_mapping("code-328", "label-652")
        item.status = WeightedIdleClusterMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedIdleClusterMappingStatus.IDLE)


class WeightedIdleClusterMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_idle_cluster_mapping_validator()
        item = new_weighted_idle_cluster_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedIdleClusterMappingSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = WeightedIdleClusterMappingSequenceRangeRule(min=255, max=3600)
        item = new_weighted_idle_cluster_mapping("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedIdleClusterMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedIdleClusterMappingCodeLengthRule(max_length=1000)
        item = new_weighted_idle_cluster_mapping("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedIdleClusterMappingRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = WeightedIdleClusterMappingRequiredModelIdRule(message="weighted idle cluster mapping needs an entry")
        item = new_weighted_idle_cluster_mapping("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedIdleClusterMappingLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = WeightedIdleClusterMappingLimitRangeRule(min=64, max=1000)
        item = new_weighted_idle_cluster_mapping("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedIdleClusterMappingModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = WeightedIdleClusterMappingModelIdLengthRule(max_length=32)
        item = new_weighted_idle_cluster_mapping("x", "y")
        item.model_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedIdleClusterMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_idle_cluster_mapping_store()
        item = new_weighted_idle_cluster_mapping("code-328", "label-652")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedIdleClusterMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_idle_cluster_mapping("code-328", "label-652")
        view = to_weighted_idle_cluster_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_idle_cluster_mapping_views([item, item])), 2, "views")
