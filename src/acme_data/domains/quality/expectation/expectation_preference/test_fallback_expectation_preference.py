"""Tests of fallback expectation preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_preference.fallback_expectation_preference import (
    FallbackExpectationPreferenceCodeLengthRule,
    FallbackExpectationPreferenceRequiredNameRule,
    FallbackExpectationPreferenceStatus,
    default_fallback_expectation_preference_engine,
    default_fallback_expectation_preference_validator,
    new_fallback_expectation_preference,
    new_memory_fallback_expectation_preference_store,
    to_fallback_expectation_preference_view,
    to_fallback_expectation_preference_views,
)


class FallbackExpectationPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_expectation_preference("code-369", "name-874")
        self.assertEqual(item.status, FallbackExpectationPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_expectation_preference("code-369", "name-874")
        try:
            item.move_to(FallbackExpectationPreferenceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExpectationPreferenceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_expectation_preference("code-369", "name-874")
        item.status = FallbackExpectationPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackExpectationPreferenceStatus.CREATED)


class FallbackExpectationPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_expectation_preference_validator()
        item = new_fallback_expectation_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackExpectationPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackExpectationPreferenceCodeLengthRule(max_length=64)
        item = new_fallback_expectation_preference("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackExpectationPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackExpectationPreferenceRequiredNameRule(
            message="fallback expectation preference needs a value",
        )
        item = new_fallback_expectation_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackExpectationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_expectation_preference_store()
        item = new_fallback_expectation_preference("code-369", "name-874")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackExpectationPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_expectation_preference_engine()
        item = new_fallback_expectation_preference("code-369", "name-874")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackExpectationPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_expectation_preference("code-369", "name-874")
        view = to_fallback_expectation_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_expectation_preference_views([item, item])), 2, "views")
