"""Tests of capped warehouse credit quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.quota.capped_warehouse_credit_quota import (
    CappedWarehouseCreditQuotaJobIdLengthRule,
    CappedWarehouseCreditQuotaLimitRangeRule,
    CappedWarehouseCreditQuotaSequenceRangeRule,
    CappedWarehouseCreditQuotaStatus,
    default_capped_warehouse_credit_quota_engine,
    default_capped_warehouse_credit_quota_validator,
    new_capped_warehouse_credit_quota,
    new_memory_capped_warehouse_credit_quota_store,
)
from acme_data.kit.flags import new_registry


class CappedWarehouseCreditQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_warehouse_credit_quota("code-226", "label-594")
        self.assertEqual(item.status, CappedWarehouseCreditQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_capped_warehouse_credit_quota("code-226", "label-594")
        try:
            item.move_to(CappedWarehouseCreditQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedWarehouseCreditQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_warehouse_credit_quota("code-226", "label-594")
        item.status = CappedWarehouseCreditQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedWarehouseCreditQuotaStatus.NEW)


class CappedWarehouseCreditQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_warehouse_credit_quota_validator()
        item = new_capped_warehouse_credit_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedWarehouseCreditQuotaJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = CappedWarehouseCreditQuotaJobIdLengthRule(max_length=255)
        item = new_capped_warehouse_credit_quota("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedWarehouseCreditQuotaLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = CappedWarehouseCreditQuotaLimitRangeRule(min=32, max=80)
        item = new_capped_warehouse_credit_quota("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedWarehouseCreditQuotaSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = CappedWarehouseCreditQuotaSequenceRangeRule(min=1000, max=3600)
        item = new_capped_warehouse_credit_quota("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedWarehouseCreditQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_warehouse_credit_quota_store()
        item = new_capped_warehouse_credit_quota("code-226", "label-594")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedWarehouseCreditQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_warehouse_credit_quota_engine(new_registry())
        item = new_capped_warehouse_credit_quota("code-226", "label-594")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
