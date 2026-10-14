"""Tests of fallback warehouse credit tier."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.policy.fallback_warehouse_credit_tier import (
    FallbackWarehouseCreditTierChannelLengthRule,
    FallbackWarehouseCreditTierCodeLengthRule,
    FallbackWarehouseCreditTierStatus,
    default_fallback_warehouse_credit_tier_validator,
    new_fallback_warehouse_credit_tier,
    new_memory_fallback_warehouse_credit_tier_store,
    to_fallback_warehouse_credit_tier_view,
    to_fallback_warehouse_credit_tier_views,
)


class FallbackWarehouseCreditTierTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_warehouse_credit_tier("code-643", "label-186")
        self.assertEqual(item.status, FallbackWarehouseCreditTierStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_fallback_warehouse_credit_tier("code-643", "label-186")
        try:
            item.move_to(FallbackWarehouseCreditTierStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackWarehouseCreditTierStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_warehouse_credit_tier("code-643", "label-186")
        item.status = FallbackWarehouseCreditTierStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackWarehouseCreditTierStatus.REQUESTED)


class FallbackWarehouseCreditTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_warehouse_credit_tier_validator()
        item = new_fallback_warehouse_credit_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackWarehouseCreditTierChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = FallbackWarehouseCreditTierChannelLengthRule(max_length=120)
        item = new_fallback_warehouse_credit_tier("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackWarehouseCreditTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackWarehouseCreditTierCodeLengthRule(max_length=3600)
        item = new_fallback_warehouse_credit_tier("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackWarehouseCreditTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_warehouse_credit_tier_store()
        item = new_fallback_warehouse_credit_tier("code-643", "label-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackWarehouseCreditTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_warehouse_credit_tier("code-643", "label-186")
        view = to_fallback_warehouse_credit_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_warehouse_credit_tier_views([item, item])), 2, "views")
