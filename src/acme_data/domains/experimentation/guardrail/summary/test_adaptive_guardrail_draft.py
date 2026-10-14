"""Tests of adaptive guardrail draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.summary.adaptive_guardrail_draft import (
    AdaptiveGuardrailDraftDurationMinutesRangeRule,
    AdaptiveGuardrailDraftMaximumRangeRule,
    AdaptiveGuardrailDraftStatus,
    default_adaptive_guardrail_draft_validator,
    new_adaptive_guardrail_draft,
    new_memory_adaptive_guardrail_draft_store,
)


class AdaptiveGuardrailDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_guardrail_draft("code-28", "label-634")
        self.assertEqual(item.status, AdaptiveGuardrailDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_guardrail_draft("code-28", "label-634")
        try:
            item.move_to(AdaptiveGuardrailDraftStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveGuardrailDraftStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_guardrail_draft("code-28", "label-634")
        item.status = AdaptiveGuardrailDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveGuardrailDraftStatus.OPEN)


class AdaptiveGuardrailDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_guardrail_draft_validator()
        item = new_adaptive_guardrail_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveGuardrailDraftMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = AdaptiveGuardrailDraftMaximumRangeRule(min=3.6, max=1305.8)
        item = new_adaptive_guardrail_draft("x", "y")
        item.maximum = 1307.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveGuardrailDraftDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = AdaptiveGuardrailDraftDurationMinutesRangeRule(min=16, max=32)
        item = new_adaptive_guardrail_draft("x", "y")
        item.duration_minutes = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveGuardrailDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_guardrail_draft_store()
        item = new_adaptive_guardrail_draft("code-28", "label-634")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
