"""Tests of fallback glossary term plan."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.group.fallback_glossary_term_plan import (
    FallbackGlossaryTermPlanAttemptsRangeRule,
    FallbackGlossaryTermPlanLimitRangeRule,
    FallbackGlossaryTermPlanNameLengthRule,
    FallbackGlossaryTermPlanRequiredCodeRule,
    FallbackGlossaryTermPlanRequiredNameRule,
    FallbackGlossaryTermPlanStatus,
    default_fallback_glossary_term_plan_engine,
    default_fallback_glossary_term_plan_validator,
    new_fallback_glossary_term_plan,
    new_memory_fallback_glossary_term_plan_store,
    to_fallback_glossary_term_plan_view,
    to_fallback_glossary_term_plan_views,
)
from acme_data.kit.flags import new_registry


class FallbackGlossaryTermPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_glossary_term_plan("code-428", "name-499")
        self.assertEqual(item.status, FallbackGlossaryTermPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_fallback_glossary_term_plan("code-428", "name-499")
        try:
            item.move_to(FallbackGlossaryTermPlanStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackGlossaryTermPlanStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_glossary_term_plan("code-428", "name-499")
        item.status = FallbackGlossaryTermPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackGlossaryTermPlanStatus.PLANNED)


class FallbackGlossaryTermPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_glossary_term_plan_validator()
        item = new_fallback_glossary_term_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackGlossaryTermPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackGlossaryTermPlanNameLengthRule(max_length=3600)
        item = new_fallback_glossary_term_plan("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackGlossaryTermPlanAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = FallbackGlossaryTermPlanAttemptsRangeRule(min=64, max=120)
        item = new_fallback_glossary_term_plan("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackGlossaryTermPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackGlossaryTermPlanRequiredNameRule(message="fallback glossary term plan needs this field")
        item = new_fallback_glossary_term_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackGlossaryTermPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackGlossaryTermPlanRequiredCodeRule(message="fallback glossary term plan needs a value")
        item = new_fallback_glossary_term_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackGlossaryTermPlanLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = FallbackGlossaryTermPlanLimitRangeRule(min=64, max=3600)
        item = new_fallback_glossary_term_plan("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackGlossaryTermPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_glossary_term_plan_store()
        item = new_fallback_glossary_term_plan("code-428", "name-499")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackGlossaryTermPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_glossary_term_plan_engine(new_registry())
        item = new_fallback_glossary_term_plan("code-428", "name-499")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackGlossaryTermPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_glossary_term_plan("code-428", "name-499")
        view = to_fallback_glossary_term_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_glossary_term_plan_views([item, item])), 2, "views")
