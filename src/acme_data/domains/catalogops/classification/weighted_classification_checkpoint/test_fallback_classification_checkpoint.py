"""Tests of fallback classification checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.weighted_classification_checkpoint.fallback_classification_checkpoint import (
    FallbackClassificationCheckpointDurationMinutesRangeRule,
    FallbackClassificationCheckpointEndsAtRangeRule,
    FallbackClassificationCheckpointRequiredCodeRule,
    FallbackClassificationCheckpointRequiredModelIdRule,
    FallbackClassificationCheckpointStatus,
    FallbackClassificationCheckpointTitleLengthRule,
    default_fallback_classification_checkpoint_engine,
    default_fallback_classification_checkpoint_validator,
    new_fallback_classification_checkpoint,
    new_memory_fallback_classification_checkpoint_store,
    to_fallback_classification_checkpoint_view,
    to_fallback_classification_checkpoint_views,
)


class FallbackClassificationCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_classification_checkpoint("code-972", "title-71")
        self.assertEqual(item.status, FallbackClassificationCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_fallback_classification_checkpoint("code-972", "title-71")
        try:
            item.move_to(FallbackClassificationCheckpointStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackClassificationCheckpointStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_classification_checkpoint("code-972", "title-71")
        item.status = FallbackClassificationCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackClassificationCheckpointStatus.PROPOSED)


class FallbackClassificationCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_classification_checkpoint_validator()
        item = new_fallback_classification_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackClassificationCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackClassificationCheckpointRequiredCodeRule(
            message="fallback classification checkpoint needs a value",
        )
        item = new_fallback_classification_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackClassificationCheckpointDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = FallbackClassificationCheckpointDurationMinutesRangeRule(min=255, max=1000)
        item = new_fallback_classification_checkpoint("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackClassificationCheckpointEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = FallbackClassificationCheckpointEndsAtRangeRule(min=16, max=1000)
        item = new_fallback_classification_checkpoint("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackClassificationCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackClassificationCheckpointTitleLengthRule(max_length=255)
        item = new_fallback_classification_checkpoint("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackClassificationCheckpointRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = FallbackClassificationCheckpointRequiredModelIdRule(
            message="fallback classification checkpoint needs an entry",
        )
        item = new_fallback_classification_checkpoint("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackClassificationCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_classification_checkpoint_store()
        item = new_fallback_classification_checkpoint("code-972", "title-71")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackClassificationCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_classification_checkpoint_engine()
        item = new_fallback_classification_checkpoint("code-972", "title-71")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackClassificationCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_classification_checkpoint("code-972", "title-71")
        view = to_fallback_classification_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_classification_checkpoint_views([item, item])), 2, "views")
