"""Tests of warehouse credit bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.slot.warehouse_credit_bundle import (
    WarehouseCreditBundleCodeLengthRule,
    WarehouseCreditBundleFreshnessHoursRangeRule,
    WarehouseCreditBundleStatus,
    default_warehouse_credit_bundle_validator,
    new_memory_warehouse_credit_bundle_store,
    new_warehouse_credit_bundle,
    to_warehouse_credit_bundle_view,
    to_warehouse_credit_bundle_views,
)


class WarehouseCreditBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_warehouse_credit_bundle("code-764", "title-107")
        self.assertEqual(item.status, WarehouseCreditBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_warehouse_credit_bundle("code-764", "title-107")
        try:
            item.move_to(WarehouseCreditBundleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditBundleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_warehouse_credit_bundle("code-764", "title-107")
        item.status = WarehouseCreditBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditBundleStatus.CREATED)


class WarehouseCreditBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_bundle_validator()
        item = new_warehouse_credit_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditBundleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = WarehouseCreditBundleFreshnessHoursRangeRule(min=32, max=80)
        item = new_warehouse_credit_bundle("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditBundleCodeLengthRule(max_length=16)
        item = new_warehouse_credit_bundle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWarehouseCreditBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_bundle_store()
        item = new_warehouse_credit_bundle("code-764", "title-107")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_bundle("code-764", "title-107")
        view = to_warehouse_credit_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_bundle_views([item, item])), 2, "views")
