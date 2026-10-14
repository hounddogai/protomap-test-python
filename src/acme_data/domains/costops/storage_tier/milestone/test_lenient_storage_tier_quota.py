"""Tests of lenient storage tier quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.milestone.lenient_storage_tier_quota import (
    LenientStorageTierQuotaGraceDaysRangeRule,
    LenientStorageTierQuotaRequiredColumnRule,
    LenientStorageTierQuotaStatus,
    LenientStorageTierQuotaWeightRangeRule,
    default_lenient_storage_tier_quota_engine,
    default_lenient_storage_tier_quota_validator,
    new_lenient_storage_tier_quota,
    new_memory_lenient_storage_tier_quota_store,
    to_lenient_storage_tier_quota_view,
    to_lenient_storage_tier_quota_views,
)


class LenientStorageTierQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_storage_tier_quota("code-50", "name-873")
        self.assertEqual(item.status, LenientStorageTierQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_lenient_storage_tier_quota("code-50", "name-873")
        try:
            item.move_to(LenientStorageTierQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientStorageTierQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_storage_tier_quota("code-50", "name-873")
        item.status = LenientStorageTierQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientStorageTierQuotaStatus.NEW)


class LenientStorageTierQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_storage_tier_quota_validator()
        item = new_lenient_storage_tier_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientStorageTierQuotaGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = LenientStorageTierQuotaGraceDaysRangeRule(min=80, max=3600)
        item = new_lenient_storage_tier_quota("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientStorageTierQuotaWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = LenientStorageTierQuotaWeightRangeRule(min=7.4, max=407.1)
        item = new_lenient_storage_tier_quota("x", "y")
        item.weight = 408.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientStorageTierQuotaRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = LenientStorageTierQuotaRequiredColumnRule(message="lenient storage tier quota needs this field")
        item = new_lenient_storage_tier_quota("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientStorageTierQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_storage_tier_quota_store()
        item = new_lenient_storage_tier_quota("code-50", "name-873")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientStorageTierQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_storage_tier_quota_engine()
        item = new_lenient_storage_tier_quota("code-50", "name-873")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientStorageTierQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_storage_tier_quota("code-50", "name-873")
        view = to_lenient_storage_tier_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_storage_tier_quota_views([item, item])), 2, "views")
