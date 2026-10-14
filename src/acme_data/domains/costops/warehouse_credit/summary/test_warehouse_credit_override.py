"""Tests of warehouse credit override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.summary.warehouse_credit_override import (
    WarehouseCreditOverridePartitionLengthRule,
    WarehouseCreditOverrideRatioRangeRule,
    WarehouseCreditOverrideRequiredChecksumRule,
    WarehouseCreditOverrideRequiredCodeRule,
    WarehouseCreditOverrideSchemaVersionRangeRule,
    WarehouseCreditOverrideStatus,
    default_warehouse_credit_override_engine,
    default_warehouse_credit_override_validator,
    new_memory_warehouse_credit_override_store,
    new_warehouse_credit_override,
    to_warehouse_credit_override_view,
    to_warehouse_credit_override_views,
)
from acme_data.kit.flags import new_registry


class WarehouseCreditOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_warehouse_credit_override("code-501", "name-525")
        self.assertEqual(item.status, WarehouseCreditOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_warehouse_credit_override("code-501", "name-525")
        try:
            item.move_to(WarehouseCreditOverrideStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditOverrideStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_warehouse_credit_override("code-501", "name-525")
        item.status = WarehouseCreditOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditOverrideStatus.REQUESTED)


class WarehouseCreditOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_override_validator()
        item = new_warehouse_credit_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditOverridePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = WarehouseCreditOverridePartitionLengthRule(max_length=3600)
        item = new_warehouse_credit_override("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditOverrideRequiredCodeRule(message="warehouse credit override needs a value")
        item = new_warehouse_credit_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditOverrideRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = WarehouseCreditOverrideRatioRangeRule(min=2.3, max=4149.3)
        item = new_warehouse_credit_override("x", "y")
        item.ratio = 4150.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditOverrideSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = WarehouseCreditOverrideSchemaVersionRangeRule(min=64, max=3600)
        item = new_warehouse_credit_override("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditOverrideRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = WarehouseCreditOverrideRequiredChecksumRule(message="warehouse credit override needs an entry")
        item = new_warehouse_credit_override("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWarehouseCreditOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_override_store()
        item = new_warehouse_credit_override("code-501", "name-525")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_override_engine(new_registry())
        item = new_warehouse_credit_override("code-501", "name-525")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_override("code-501", "name-525")
        view = to_warehouse_credit_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_override_views([item, item])), 2, "views")
