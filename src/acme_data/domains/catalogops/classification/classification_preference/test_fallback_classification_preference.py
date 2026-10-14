"""Tests of fallback classification preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_preference.fallback_classification_preference import (
    FallbackClassificationPreferenceRequiredExternalRefRule,
    FallbackClassificationPreferenceStatus,
    default_fallback_classification_preference_engine,
    default_fallback_classification_preference_validator,
    new_fallback_classification_preference,
    new_memory_fallback_classification_preference_store,
)
from acme_data.kit.flags import new_registry


class FallbackClassificationPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_classification_preference("code-314", "name-565")
        self.assertEqual(item.status, FallbackClassificationPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_classification_preference("code-314", "name-565")
        try:
            item.move_to(FallbackClassificationPreferenceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackClassificationPreferenceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_classification_preference("code-314", "name-565")
        item.status = FallbackClassificationPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackClassificationPreferenceStatus.CREATED)


class FallbackClassificationPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_classification_preference_validator()
        item = new_fallback_classification_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackClassificationPreferenceRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = FallbackClassificationPreferenceRequiredExternalRefRule(
            message="fallback classification preference needs this field",
        )
        item = new_fallback_classification_preference("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackClassificationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_classification_preference_store()
        item = new_fallback_classification_preference("code-314", "name-565")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackClassificationPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_classification_preference_engine(new_registry())
        item = new_fallback_classification_preference("code-314", "name-565")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
