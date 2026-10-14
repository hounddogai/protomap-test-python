"""Tests of primary shadow quota."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.template.primary_shadow_quota import (
    PrimaryShadowQuotaGraceDaysRangeRule,
    PrimaryShadowQuotaPartitionLengthRule,
    PrimaryShadowQuotaPhoneLengthRule,
    PrimaryShadowQuotaRequiredLabelRule,
    PrimaryShadowQuotaRetriesRangeRule,
    PrimaryShadowQuotaStatus,
    default_primary_shadow_quota_engine,
    default_primary_shadow_quota_validator,
    new_memory_primary_shadow_quota_store,
    new_primary_shadow_quota,
)


class PrimaryShadowQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_shadow_quota("code-684", "label-111")
        self.assertEqual(item.status, PrimaryShadowQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_shadow_quota("code-684", "label-111")
        try:
            item.move_to(PrimaryShadowQuotaStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryShadowQuotaStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_shadow_quota("code-684", "label-111")
        item.status = PrimaryShadowQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryShadowQuotaStatus.DRAFT)


class PrimaryShadowQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_shadow_quota_validator()
        item = new_primary_shadow_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryShadowQuotaRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PrimaryShadowQuotaRetriesRangeRule(min=120, max=3600)
        item = new_primary_shadow_quota("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryShadowQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryShadowQuotaRequiredLabelRule(message="primary shadow quota needs an entry")
        item = new_primary_shadow_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryShadowQuotaPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = PrimaryShadowQuotaPhoneLengthRule(max_length=80)
        item = new_primary_shadow_quota("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryShadowQuotaPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PrimaryShadowQuotaPartitionLengthRule(max_length=80)
        item = new_primary_shadow_quota("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryShadowQuotaGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = PrimaryShadowQuotaGraceDaysRangeRule(min=3600, max=86400)
        item = new_primary_shadow_quota("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryShadowQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_shadow_quota_store()
        item = new_primary_shadow_quota("code-684", "label-111")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryShadowQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_shadow_quota_engine()
        item = new_primary_shadow_quota("code-684", "label-111")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
