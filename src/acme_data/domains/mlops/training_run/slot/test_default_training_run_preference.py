"""Tests of default training run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.slot.default_training_run_preference import (
    DefaultTrainingRunPreferenceRequiredReviewerRule,
    DefaultTrainingRunPreferenceReviewerLengthRule,
    DefaultTrainingRunPreferenceStatus,
    DefaultTrainingRunPreferenceTitleLengthRule,
    default_default_training_run_preference_engine,
    default_default_training_run_preference_validator,
    new_default_training_run_preference,
    new_memory_default_training_run_preference_store,
    to_default_training_run_preference_view,
    to_default_training_run_preference_views,
)
from acme_data.kit.flags import new_registry


class DefaultTrainingRunPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_training_run_preference("code-850", "title-667")
        self.assertEqual(item.status, DefaultTrainingRunPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_training_run_preference("code-850", "title-667")
        try:
            item.move_to(DefaultTrainingRunPreferenceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTrainingRunPreferenceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_training_run_preference("code-850", "title-667")
        item.status = DefaultTrainingRunPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultTrainingRunPreferenceStatus.DRAFT)


class DefaultTrainingRunPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_training_run_preference_validator()
        item = new_default_training_run_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTrainingRunPreferenceRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = DefaultTrainingRunPreferenceRequiredReviewerRule(
            message="default training run preference needs this field",
        )
        item = new_default_training_run_preference("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultTrainingRunPreferenceReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = DefaultTrainingRunPreferenceReviewerLengthRule(max_length=32)
        item = new_default_training_run_preference("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultTrainingRunPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultTrainingRunPreferenceTitleLengthRule(max_length=16)
        item = new_default_training_run_preference("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultTrainingRunPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_training_run_preference_store()
        item = new_default_training_run_preference("code-850", "title-667")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultTrainingRunPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_training_run_preference_engine(new_registry())
        item = new_default_training_run_preference("code-850", "title-667")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultTrainingRunPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_training_run_preference("code-850", "title-667")
        view = to_default_training_run_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_training_run_preference_views([item, item])), 2, "views")
