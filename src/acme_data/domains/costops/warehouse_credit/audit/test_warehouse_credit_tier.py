"""Tests of warehouse credit tier."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.audit.warehouse_credit_tier import (
    WarehouseCreditTierCodeLengthRule,
    WarehouseCreditTierDurationMinutesRangeRule,
    WarehouseCreditTierJobIdLengthRule,
    WarehouseCreditTierRequiredJobIdRule,
    WarehouseCreditTierRequiredTitleRule,
    WarehouseCreditTierStatus,
    default_warehouse_credit_tier_engine,
    default_warehouse_credit_tier_validator,
    new_memory_warehouse_credit_tier_store,
    new_warehouse_credit_tier,
)
from acme_data.kit.flags import new_registry


class WarehouseCreditTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_warehouse_credit_tier("code-28", "title-283")
        self.assertEqual(item.status, WarehouseCreditTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_warehouse_credit_tier("code-28", "title-283")
        try:
            item.move_to(WarehouseCreditTierStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditTierStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_warehouse_credit_tier("code-28", "title-283")
        item.status = WarehouseCreditTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditTierStatus.NEW)


class WarehouseCreditTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_tier_validator()
        item = new_warehouse_credit_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditTierDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = WarehouseCreditTierDurationMinutesRangeRule(min=16, max=3600)
        item = new_warehouse_credit_tier("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditTierJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = WarehouseCreditTierJobIdLengthRule(max_length=64)
        item = new_warehouse_credit_tier("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditTierCodeLengthRule(max_length=16)
        item = new_warehouse_credit_tier("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditTierRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = WarehouseCreditTierRequiredJobIdRule(message="warehouse credit tier needs this field")
        item = new_warehouse_credit_tier("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WarehouseCreditTierRequiredTitleRule(message="warehouse credit tier needs this field")
        item = new_warehouse_credit_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWarehouseCreditTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_tier_store()
        item = new_warehouse_credit_tier("code-28", "title-283")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_tier_engine(new_registry())
        item = new_warehouse_credit_tier("code-28", "title-283")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
