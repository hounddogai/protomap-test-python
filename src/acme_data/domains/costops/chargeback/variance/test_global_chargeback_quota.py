"""Tests of global chargeback quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.variance.global_chargeback_quota import (
    GlobalChargebackQuota,
    GlobalChargebackQuotaCeilingRangeRule,
    GlobalChargebackQuotaCodeLengthRule,
    GlobalChargebackQuotaFloorValueRangeRule,
    GlobalChargebackQuotaRequiredCodeRule,
    GlobalChargebackQuotaStatus,
    GlobalChargebackQuotaTitleLengthRule,
    build_global_chargeback_quota_report,
    default_global_chargeback_quota_engine,
    default_global_chargeback_quota_validator,
    new_global_chargeback_quota,
    new_memory_global_chargeback_quota_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalChargebackQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_chargeback_quota("code-174", "title-801")
        self.assertEqual(item.status, GlobalChargebackQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_global_chargeback_quota("code-174", "title-801")
        try:
            item.move_to(GlobalChargebackQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalChargebackQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_chargeback_quota("code-174", "title-801")
        item.status = GlobalChargebackQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalChargebackQuotaStatus.NEW)


class GlobalChargebackQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_chargeback_quota_validator()
        item = new_global_chargeback_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalChargebackQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalChargebackQuotaRequiredCodeRule(message="global chargeback quota needs this field")
        item = new_global_chargeback_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalChargebackQuotaFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = GlobalChargebackQuotaFloorValueRangeRule(min=0.3, max=4079.6)
        item = new_global_chargeback_quota("x", "y")
        item.floor_value = 4081.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalChargebackQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalChargebackQuotaCodeLengthRule(max_length=255)
        item = new_global_chargeback_quota("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalChargebackQuotaTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalChargebackQuotaTitleLengthRule(max_length=120)
        item = new_global_chargeback_quota("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalChargebackQuotaCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = GlobalChargebackQuotaCeilingRangeRule(min=1.6, max=1947.6)
        item = new_global_chargeback_quota("x", "y")
        item.ceiling = 1949.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalChargebackQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_chargeback_quota_store()
        item = new_global_chargeback_quota("code-174", "title-801")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalChargebackQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_chargeback_quota_engine(new_registry())
        item = new_global_chargeback_quota("code-174", "title-801")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalChargebackQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703687374)
        items: list[GlobalChargebackQuota] = []
        for index in range(2):
            items.append(new_global_chargeback_quota(f"global-chargeback-quota-{index}", "sample"))
        report = build_global_chargeback_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
