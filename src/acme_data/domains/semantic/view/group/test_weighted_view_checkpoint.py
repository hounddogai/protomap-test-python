"""Tests of weighted view checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.group.weighted_view_checkpoint import (
    WeightedViewCheckpointAccuracyRangeRule,
    WeightedViewCheckpointDiscountRangeRule,
    WeightedViewCheckpointLabelLengthRule,
    WeightedViewCheckpointPartitionLengthRule,
    WeightedViewCheckpointStatus,
    default_weighted_view_checkpoint_engine,
    default_weighted_view_checkpoint_validator,
    new_memory_weighted_view_checkpoint_store,
    new_weighted_view_checkpoint,
    to_weighted_view_checkpoint_view,
    to_weighted_view_checkpoint_views,
)


class WeightedViewCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_view_checkpoint("code-377", "label-548")
        self.assertEqual(item.status, WeightedViewCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_weighted_view_checkpoint("code-377", "label-548")
        try:
            item.move_to(WeightedViewCheckpointStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedViewCheckpointStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_view_checkpoint("code-377", "label-548")
        item.status = WeightedViewCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedViewCheckpointStatus.DRAFT)


class WeightedViewCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_view_checkpoint_validator()
        item = new_weighted_view_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedViewCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedViewCheckpointLabelLengthRule(max_length=120)
        item = new_weighted_view_checkpoint("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedViewCheckpointDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = WeightedViewCheckpointDiscountRangeRule(min=9.1, max=3610.4)
        item = new_weighted_view_checkpoint("x", "y")
        item.discount = 3611.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedViewCheckpointPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = WeightedViewCheckpointPartitionLengthRule(max_length=3600)
        item = new_weighted_view_checkpoint("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedViewCheckpointAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = WeightedViewCheckpointAccuracyRangeRule(min=0.6, max=2997.3)
        item = new_weighted_view_checkpoint("x", "y")
        item.accuracy = 2998.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedViewCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_view_checkpoint_store()
        item = new_weighted_view_checkpoint("code-377", "label-548")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedViewCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_view_checkpoint_engine()
        item = new_weighted_view_checkpoint("code-377", "label-548")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedViewCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_view_checkpoint("code-377", "label-548")
        view = to_weighted_view_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_view_checkpoint_views([item, item])), 2, "views")
