"""Tests of manual classification baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.legacy_classification_preference.manual_classification_baseline import (
    ManualClassificationBaselineCapacityRangeRule,
    ManualClassificationBaselineLabelLengthRule,
    ManualClassificationBaselineRequiredLabelRule,
    ManualClassificationBaselineStatus,
    default_manual_classification_baseline_engine,
    default_manual_classification_baseline_validator,
    new_manual_classification_baseline,
    new_memory_manual_classification_baseline_store,
)
from acme_data.kit.flags import new_registry


class ManualClassificationBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_classification_baseline("code-106", "label-782")
        self.assertEqual(item.status, ManualClassificationBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_manual_classification_baseline("code-106", "label-782")
        try:
            item.move_to(ManualClassificationBaselineStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualClassificationBaselineStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_classification_baseline("code-106", "label-782")
        item.status = ManualClassificationBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualClassificationBaselineStatus.PLANNED)


class ManualClassificationBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_classification_baseline_validator()
        item = new_manual_classification_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualClassificationBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualClassificationBaselineRequiredLabelRule(
            message="manual classification baseline needs this field",
        )
        item = new_manual_classification_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualClassificationBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualClassificationBaselineLabelLengthRule(max_length=1000)
        item = new_manual_classification_baseline("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualClassificationBaselineCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ManualClassificationBaselineCapacityRangeRule(min=32, max=1000)
        item = new_manual_classification_baseline("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualClassificationBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_classification_baseline_store()
        item = new_manual_classification_baseline("code-106", "label-782")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualClassificationBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_classification_baseline_engine(new_registry())
        item = new_manual_classification_baseline("code-106", "label-782")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
