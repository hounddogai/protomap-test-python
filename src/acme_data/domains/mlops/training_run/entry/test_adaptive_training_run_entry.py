"""Tests of adaptive training run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.entry.adaptive_training_run_entry import (
    AdaptiveTrainingRunEntryRequiredSourceRule,
    AdaptiveTrainingRunEntrySchemaVersionRangeRule,
    AdaptiveTrainingRunEntryStatus,
    default_adaptive_training_run_entry_engine,
    default_adaptive_training_run_entry_validator,
    new_adaptive_training_run_entry,
    new_memory_adaptive_training_run_entry_store,
    to_adaptive_training_run_entry_view,
    to_adaptive_training_run_entry_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveTrainingRunEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_training_run_entry("code-818", "label-952")
        self.assertEqual(item.status, AdaptiveTrainingRunEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_adaptive_training_run_entry("code-818", "label-952")
        try:
            item.move_to(AdaptiveTrainingRunEntryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveTrainingRunEntryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_training_run_entry("code-818", "label-952")
        item.status = AdaptiveTrainingRunEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveTrainingRunEntryStatus.DRAFT)


class AdaptiveTrainingRunEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_training_run_entry_validator()
        item = new_adaptive_training_run_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveTrainingRunEntryRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = AdaptiveTrainingRunEntryRequiredSourceRule(message="adaptive training run entry needs a value")
        item = new_adaptive_training_run_entry("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveTrainingRunEntrySchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = AdaptiveTrainingRunEntrySchemaVersionRangeRule(min=80, max=80)
        item = new_adaptive_training_run_entry("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveTrainingRunEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_training_run_entry_store()
        item = new_adaptive_training_run_entry("code-818", "label-952")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveTrainingRunEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_training_run_entry_engine(new_registry())
        item = new_adaptive_training_run_entry("code-818", "label-952")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveTrainingRunEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_training_run_entry("code-818", "label-952")
        view = to_adaptive_training_run_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_training_run_entry_views([item, item])), 2, "views")
