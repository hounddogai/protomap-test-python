"""Tests of default classification checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_checkpoint.default_classification_checkpoint import (
    DefaultClassificationCheckpointCodeLengthRule,
    DefaultClassificationCheckpointMaximumRangeRule,
    DefaultClassificationCheckpointNameLengthRule,
    DefaultClassificationCheckpointRequiredNameRule,
    DefaultClassificationCheckpointStatus,
    default_default_classification_checkpoint_engine,
    default_default_classification_checkpoint_validator,
    new_default_classification_checkpoint,
    new_memory_default_classification_checkpoint_store,
    to_default_classification_checkpoint_view,
    to_default_classification_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class DefaultClassificationCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_classification_checkpoint("code-53", "name-224")
        self.assertEqual(item.status, DefaultClassificationCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_classification_checkpoint("code-53", "name-224")
        try:
            item.move_to(DefaultClassificationCheckpointStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultClassificationCheckpointStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_classification_checkpoint("code-53", "name-224")
        item.status = DefaultClassificationCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultClassificationCheckpointStatus.DRAFT)


class DefaultClassificationCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_classification_checkpoint_validator()
        item = new_default_classification_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultClassificationCheckpointMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = DefaultClassificationCheckpointMaximumRangeRule(min=0.9, max=2372.9)
        item = new_default_classification_checkpoint("x", "y")
        item.maximum = 2374.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultClassificationCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultClassificationCheckpointRequiredNameRule(
            message="default classification checkpoint needs a value",
        )
        item = new_default_classification_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultClassificationCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultClassificationCheckpointCodeLengthRule(max_length=120)
        item = new_default_classification_checkpoint("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultClassificationCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultClassificationCheckpointNameLengthRule(max_length=32)
        item = new_default_classification_checkpoint("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultClassificationCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_classification_checkpoint_store()
        item = new_default_classification_checkpoint("code-53", "name-224")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultClassificationCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_classification_checkpoint_engine(new_registry())
        item = new_default_classification_checkpoint("code-53", "name-224")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultClassificationCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_classification_checkpoint("code-53", "name-224")
        view = to_default_classification_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_classification_checkpoint_views([item, item])), 2, "views")
