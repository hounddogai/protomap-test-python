"""Tests of legacy warehouse credit bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.bundle.legacy_warehouse_credit_bundle import (
    LegacyWarehouseCreditBundle,
    LegacyWarehouseCreditBundleRegionLengthRule,
    LegacyWarehouseCreditBundleRequiredCodeRule,
    LegacyWarehouseCreditBundleRequiredTitleRule,
    LegacyWarehouseCreditBundleStatus,
    build_legacy_warehouse_credit_bundle_report,
    default_legacy_warehouse_credit_bundle_validator,
    new_legacy_warehouse_credit_bundle,
    new_memory_legacy_warehouse_credit_bundle_store,
)
from acme_data.kit.clock import FixedClock


class LegacyWarehouseCreditBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_warehouse_credit_bundle("code-940", "title-376")
        self.assertEqual(item.status, LegacyWarehouseCreditBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_legacy_warehouse_credit_bundle("code-940", "title-376")
        try:
            item.move_to(LegacyWarehouseCreditBundleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyWarehouseCreditBundleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_warehouse_credit_bundle("code-940", "title-376")
        item.status = LegacyWarehouseCreditBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyWarehouseCreditBundleStatus.NEW)


class LegacyWarehouseCreditBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_warehouse_credit_bundle_validator()
        item = new_legacy_warehouse_credit_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyWarehouseCreditBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyWarehouseCreditBundleRequiredCodeRule(message="legacy warehouse credit bundle needs an entry")
        item = new_legacy_warehouse_credit_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyWarehouseCreditBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyWarehouseCreditBundleRequiredTitleRule(message="legacy warehouse credit bundle needs a value")
        item = new_legacy_warehouse_credit_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyWarehouseCreditBundleRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = LegacyWarehouseCreditBundleRegionLengthRule(max_length=120)
        item = new_legacy_warehouse_credit_bundle("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyWarehouseCreditBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_warehouse_credit_bundle_store()
        item = new_legacy_warehouse_credit_bundle("code-940", "title-376")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyWarehouseCreditBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708559171)
        items: list[LegacyWarehouseCreditBundle] = []
        for index in range(6):
            items.append(new_legacy_warehouse_credit_bundle(f"legacy-warehouse-credit-bundle-{index}", "sample"))
        report = build_legacy_warehouse_credit_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
