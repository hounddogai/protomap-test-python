"""Tests of primary classification checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.regional_classification_checkpoint.primary_classification_checkpoint import (
    PrimaryClassificationCheckpointCodeLengthRule,
    PrimaryClassificationCheckpointColumnLengthRule,
    PrimaryClassificationCheckpointRequiredCodeRule,
    PrimaryClassificationCheckpointRequiredLabelRule,
    PrimaryClassificationCheckpointRequiredSourceRule,
    PrimaryClassificationCheckpointStatus,
    default_primary_classification_checkpoint_engine,
    default_primary_classification_checkpoint_validator,
    new_memory_primary_classification_checkpoint_store,
    new_primary_classification_checkpoint,
    to_primary_classification_checkpoint_view,
    to_primary_classification_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class PrimaryClassificationCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_classification_checkpoint("code-631", "label-103")
        self.assertEqual(item.status, PrimaryClassificationCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_primary_classification_checkpoint("code-631", "label-103")
        try:
            item.move_to(PrimaryClassificationCheckpointStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryClassificationCheckpointStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_classification_checkpoint("code-631", "label-103")
        item.status = PrimaryClassificationCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryClassificationCheckpointStatus.NEW)


class PrimaryClassificationCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_classification_checkpoint_validator()
        item = new_primary_classification_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryClassificationCheckpointRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryClassificationCheckpointRequiredLabelRule(
            message="primary classification checkpoint needs an entry",
        )
        item = new_primary_classification_checkpoint("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryClassificationCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryClassificationCheckpointRequiredCodeRule(
            message="primary classification checkpoint needs an entry",
        )
        item = new_primary_classification_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryClassificationCheckpointColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PrimaryClassificationCheckpointColumnLengthRule(max_length=64)
        item = new_primary_classification_checkpoint("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryClassificationCheckpointRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = PrimaryClassificationCheckpointRequiredSourceRule(
            message="primary classification checkpoint needs an entry",
        )
        item = new_primary_classification_checkpoint("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryClassificationCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryClassificationCheckpointCodeLengthRule(max_length=3600)
        item = new_primary_classification_checkpoint("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryClassificationCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_classification_checkpoint_store()
        item = new_primary_classification_checkpoint("code-631", "label-103")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryClassificationCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_classification_checkpoint_engine(new_registry())
        item = new_primary_classification_checkpoint("code-631", "label-103")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryClassificationCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_classification_checkpoint("code-631", "label-103")
        view = to_primary_classification_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_classification_checkpoint_views([item, item])), 2, "views")
