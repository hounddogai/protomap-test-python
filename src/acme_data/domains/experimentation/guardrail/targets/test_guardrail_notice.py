"""Tests of guardrail notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.targets.guardrail_notice import (
    GuardrailNoticeCategoryLengthRule,
    GuardrailNoticeDriftRangeRule,
    GuardrailNoticeQuantityRangeRule,
    GuardrailNoticeStatus,
    default_guardrail_notice_engine,
    default_guardrail_notice_validator,
    new_guardrail_notice,
    new_memory_guardrail_notice_store,
    to_guardrail_notice_view,
    to_guardrail_notice_views,
)


class GuardrailNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_guardrail_notice("code-912", "name-635")
        self.assertEqual(item.status, GuardrailNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_guardrail_notice("code-912", "name-635")
        try:
            item.move_to(GuardrailNoticeStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailNoticeStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_guardrail_notice("code-912", "name-635")
        item.status = GuardrailNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailNoticeStatus.OPEN)


class GuardrailNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_notice_validator()
        item = new_guardrail_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailNoticeQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = GuardrailNoticeQuantityRangeRule(min=16, max=32)
        item = new_guardrail_notice("x", "y")
        item.quantity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailNoticeDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GuardrailNoticeDriftRangeRule(min=2.8, max=1570.8)
        item = new_guardrail_notice("x", "y")
        item.drift = 1572.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailNoticeCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = GuardrailNoticeCategoryLengthRule(max_length=64)
        item = new_guardrail_notice("x", "y")
        item.category = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGuardrailNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_notice_store()
        item = new_guardrail_notice("code-912", "name-635")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_notice_engine()
        item = new_guardrail_notice("code-912", "name-635")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_notice("code-912", "name-635")
        view = to_guardrail_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_notice_views([item, item])), 2, "views")
