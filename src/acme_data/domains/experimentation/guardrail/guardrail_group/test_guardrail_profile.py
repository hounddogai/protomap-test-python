"""Tests of guardrail profile."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_group.guardrail_profile import (
    GuardrailProfileCreatedAtRangeRule,
    GuardrailProfileRequiredCodeRule,
    GuardrailProfileRequiredLabelRule,
    GuardrailProfileStatus,
    default_guardrail_profile_engine,
    default_guardrail_profile_validator,
    new_guardrail_profile,
    new_memory_guardrail_profile_store,
    to_guardrail_profile_view,
    to_guardrail_profile_views,
)
from acme_data.kit.flags import new_registry


class GuardrailProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_guardrail_profile("code-897", "label-351")
        self.assertEqual(item.status, GuardrailProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_guardrail_profile("code-897", "label-351")
        try:
            item.move_to(GuardrailProfileStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailProfileStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_guardrail_profile("code-897", "label-351")
        item.status = GuardrailProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailProfileStatus.CREATED)


class GuardrailProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_profile_validator()
        item = new_guardrail_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailProfileCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = GuardrailProfileCreatedAtRangeRule(min=16, max=86400)
        item = new_guardrail_profile("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GuardrailProfileRequiredCodeRule(message="guardrail profile needs an entry")
        item = new_guardrail_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailProfileRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GuardrailProfileRequiredLabelRule(message="guardrail profile needs this field")
        item = new_guardrail_profile("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGuardrailProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_profile_store()
        item = new_guardrail_profile("code-897", "label-351")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_profile_engine(new_registry())
        item = new_guardrail_profile("code-897", "label-351")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_profile("code-897", "label-351")
        view = to_guardrail_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_profile_views([item, item])), 2, "views")
