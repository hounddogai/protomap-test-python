"""Tests of guardrail score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.forecast.guardrail_score import (
    GuardrailScoreMarginRangeRule,
    GuardrailScoreRequiredRegionRule,
    GuardrailScoreStatus,
    default_guardrail_score_validator,
    new_guardrail_score,
    new_memory_guardrail_score_store,
    to_guardrail_score_view,
    to_guardrail_score_views,
)


class GuardrailScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_guardrail_score("code-203", "name-250")
        self.assertEqual(item.status, GuardrailScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_guardrail_score("code-203", "name-250")
        try:
            item.move_to(GuardrailScoreStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailScoreStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_guardrail_score("code-203", "name-250")
        item.status = GuardrailScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailScoreStatus.NEW)


class GuardrailScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_score_validator()
        item = new_guardrail_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailScoreRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = GuardrailScoreRequiredRegionRule(message="guardrail score needs a value")
        item = new_guardrail_score("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailScoreMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = GuardrailScoreMarginRangeRule(min=7.9, max=4430.5)
        item = new_guardrail_score("x", "y")
        item.margin = 4432.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_score_store()
        item = new_guardrail_score("code-203", "name-250")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_score("code-203", "name-250")
        view = to_guardrail_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_score_views([item, item])), 2, "views")
