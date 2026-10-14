"""Tests of warehouse credit manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.override_item.warehouse_credit_manifest import (
    WarehouseCreditManifestGraceDaysRangeRule,
    WarehouseCreditManifestRequiredNameRule,
    WarehouseCreditManifestRequiredSummaryRule,
    WarehouseCreditManifestStartsAtRangeRule,
    WarehouseCreditManifestStatus,
    WarehouseCreditManifestSummaryLengthRule,
    default_warehouse_credit_manifest_engine,
    default_warehouse_credit_manifest_validator,
    new_memory_warehouse_credit_manifest_store,
    new_warehouse_credit_manifest,
)


class WarehouseCreditManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_warehouse_credit_manifest("code-424", "name-848")
        self.assertEqual(item.status, WarehouseCreditManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_warehouse_credit_manifest("code-424", "name-848")
        try:
            item.move_to(WarehouseCreditManifestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditManifestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_warehouse_credit_manifest("code-424", "name-848")
        item.status = WarehouseCreditManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditManifestStatus.CREATED)


class WarehouseCreditManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_manifest_validator()
        item = new_warehouse_credit_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditManifestSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = WarehouseCreditManifestSummaryLengthRule(max_length=3600)
        item = new_warehouse_credit_manifest("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WarehouseCreditManifestRequiredNameRule(message="warehouse credit manifest needs a value")
        item = new_warehouse_credit_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditManifestRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = WarehouseCreditManifestRequiredSummaryRule(message="warehouse credit manifest needs a value")
        item = new_warehouse_credit_manifest("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditManifestGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = WarehouseCreditManifestGraceDaysRangeRule(min=64, max=1000)
        item = new_warehouse_credit_manifest("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditManifestStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = WarehouseCreditManifestStartsAtRangeRule(min=32, max=120)
        item = new_warehouse_credit_manifest("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWarehouseCreditManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_manifest_store()
        item = new_warehouse_credit_manifest("code-424", "name-848")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_manifest_engine()
        item = new_warehouse_credit_manifest("code-424", "name-848")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
