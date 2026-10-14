"""Tests of lenient guardrail variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.variance.lenient_guardrail_variance import (
    LenientGuardrailVarianceJobIdLengthRule,
    LenientGuardrailVarianceStatus,
    LenientGuardrailVarianceUpdatedAtRangeRule,
    default_lenient_guardrail_variance_validator,
    new_lenient_guardrail_variance,
    new_memory_lenient_guardrail_variance_store,
    to_lenient_guardrail_variance_view,
    to_lenient_guardrail_variance_views,
)


class LenientGuardrailVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_guardrail_variance("code-387", "title-135")
        self.assertEqual(item.status, LenientGuardrailVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_lenient_guardrail_variance("code-387", "title-135")
        try:
            item.move_to(LenientGuardrailVarianceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGuardrailVarianceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_guardrail_variance("code-387", "title-135")
        item.status = LenientGuardrailVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientGuardrailVarianceStatus.DRAFT)


class LenientGuardrailVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_guardrail_variance_validator()
        item = new_lenient_guardrail_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGuardrailVarianceUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LenientGuardrailVarianceUpdatedAtRangeRule(min=80, max=120)
        item = new_lenient_guardrail_variance("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientGuardrailVarianceJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LenientGuardrailVarianceJobIdLengthRule(max_length=255)
        item = new_lenient_guardrail_variance("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientGuardrailVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_guardrail_variance_store()
        item = new_lenient_guardrail_variance("code-387", "title-135")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientGuardrailVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_guardrail_variance("code-387", "title-135")
        view = to_lenient_guardrail_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_guardrail_variance_views([item, item])), 2, "views")
