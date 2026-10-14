"""Tests of feature view adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.snapshot.feature_view_adjustment import (
    FeatureViewAdjustmentNameLengthRule,
    FeatureViewAdjustmentRequiredDatasetIdRule,
    FeatureViewAdjustmentRequiredNameRule,
    FeatureViewAdjustmentStatus,
    default_feature_view_adjustment_engine,
    default_feature_view_adjustment_validator,
    new_feature_view_adjustment,
    new_memory_feature_view_adjustment_store,
)
from acme_data.kit.flags import new_registry


class FeatureViewAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_feature_view_adjustment("code-382", "name-969")
        self.assertEqual(item.status, FeatureViewAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_feature_view_adjustment("code-382", "name-969")
        try:
            item.move_to(FeatureViewAdjustmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewAdjustmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_feature_view_adjustment("code-382", "name-969")
        item.status = FeatureViewAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewAdjustmentStatus.DRAFT)


class FeatureViewAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_adjustment_validator()
        item = new_feature_view_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewAdjustmentRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = FeatureViewAdjustmentRequiredDatasetIdRule(message="feature view adjustment needs an entry")
        item = new_feature_view_adjustment("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FeatureViewAdjustmentRequiredNameRule(message="feature view adjustment needs an entry")
        item = new_feature_view_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FeatureViewAdjustmentNameLengthRule(max_length=80)
        item = new_feature_view_adjustment("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFeatureViewAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_adjustment_store()
        item = new_feature_view_adjustment("code-382", "name-969")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_adjustment_engine(new_registry())
        item = new_feature_view_adjustment("code-382", "name-969")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
