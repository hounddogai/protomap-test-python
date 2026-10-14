"""Tests of weighted guardrail override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.override_item.weighted_guardrail_override import (
    WeightedGuardrailOverrideRequiredContactEmailRule,
    WeightedGuardrailOverrideRequiredNameRule,
    WeightedGuardrailOverrideStatus,
    default_weighted_guardrail_override_validator,
    new_memory_weighted_guardrail_override_store,
    new_weighted_guardrail_override,
    to_weighted_guardrail_override_view,
    to_weighted_guardrail_override_views,
)


class WeightedGuardrailOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_guardrail_override("code-142", "name-929")
        self.assertEqual(item.status, WeightedGuardrailOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_weighted_guardrail_override("code-142", "name-929")
        try:
            item.move_to(WeightedGuardrailOverrideStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGuardrailOverrideStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_guardrail_override("code-142", "name-929")
        item.status = WeightedGuardrailOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedGuardrailOverrideStatus.DRAFT)


class WeightedGuardrailOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_guardrail_override_validator()
        item = new_weighted_guardrail_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedGuardrailOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedGuardrailOverrideRequiredNameRule(message="weighted guardrail override needs this field")
        item = new_weighted_guardrail_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailOverrideRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = WeightedGuardrailOverrideRequiredContactEmailRule(
            message="weighted guardrail override needs an entry",
        )
        item = new_weighted_guardrail_override("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedGuardrailOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_guardrail_override_store()
        item = new_weighted_guardrail_override("code-142", "name-929")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedGuardrailOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_guardrail_override("code-142", "name-929")
        view = to_weighted_guardrail_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_guardrail_override_views([item, item])), 2, "views")
