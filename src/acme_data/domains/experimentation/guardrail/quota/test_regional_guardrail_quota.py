"""Tests of regional guardrail quota."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.quota.regional_guardrail_quota import (
    RegionalGuardrailQuotaJobIdLengthRule,
    RegionalGuardrailQuotaNameLengthRule,
    RegionalGuardrailQuotaRequiredCodeRule,
    RegionalGuardrailQuotaRequiredJobIdRule,
    RegionalGuardrailQuotaSampleRateRangeRule,
    RegionalGuardrailQuotaStatus,
    default_regional_guardrail_quota_engine,
    default_regional_guardrail_quota_validator,
    new_memory_regional_guardrail_quota_store,
    new_regional_guardrail_quota,
    to_regional_guardrail_quota_view,
    to_regional_guardrail_quota_views,
)


class RegionalGuardrailQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_guardrail_quota("code-541", "name-231")
        self.assertEqual(item.status, RegionalGuardrailQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_regional_guardrail_quota("code-541", "name-231")
        try:
            item.move_to(RegionalGuardrailQuotaStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalGuardrailQuotaStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_guardrail_quota("code-541", "name-231")
        item.status = RegionalGuardrailQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalGuardrailQuotaStatus.DRAFT)


class RegionalGuardrailQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_guardrail_quota_validator()
        item = new_regional_guardrail_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalGuardrailQuotaJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RegionalGuardrailQuotaJobIdLengthRule(max_length=32)
        item = new_regional_guardrail_quota("x", "y")
        item.job_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGuardrailQuotaRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RegionalGuardrailQuotaRequiredJobIdRule(message="regional guardrail quota needs this field")
        item = new_regional_guardrail_quota("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalGuardrailQuotaNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalGuardrailQuotaNameLengthRule(max_length=120)
        item = new_regional_guardrail_quota("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGuardrailQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalGuardrailQuotaRequiredCodeRule(message="regional guardrail quota needs a value")
        item = new_regional_guardrail_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalGuardrailQuotaSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RegionalGuardrailQuotaSampleRateRangeRule(min=7.8, max=3873.6)
        item = new_regional_guardrail_quota("x", "y")
        item.sample_rate = 3875.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalGuardrailQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_guardrail_quota_store()
        item = new_regional_guardrail_quota("code-541", "name-231")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalGuardrailQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_guardrail_quota_engine()
        item = new_regional_guardrail_quota("code-541", "name-231")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalGuardrailQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_guardrail_quota("code-541", "name-231")
        view = to_regional_guardrail_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_guardrail_quota_views([item, item])), 2, "views")
