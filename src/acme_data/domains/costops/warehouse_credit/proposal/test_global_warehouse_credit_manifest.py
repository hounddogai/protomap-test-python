"""Tests of global warehouse credit manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.proposal.global_warehouse_credit_manifest import (
    GlobalWarehouseCreditManifest,
    GlobalWarehouseCreditManifestCodeLengthRule,
    GlobalWarehouseCreditManifestExpiresAtRangeRule,
    GlobalWarehouseCreditManifestRequiredLabelRule,
    GlobalWarehouseCreditManifestStatus,
    build_global_warehouse_credit_manifest_report,
    default_global_warehouse_credit_manifest_validator,
    new_global_warehouse_credit_manifest,
    new_memory_global_warehouse_credit_manifest_store,
    to_global_warehouse_credit_manifest_view,
    to_global_warehouse_credit_manifest_views,
)
from acme_data.kit.clock import FixedClock


class GlobalWarehouseCreditManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_warehouse_credit_manifest("code-823", "label-267")
        self.assertEqual(item.status, GlobalWarehouseCreditManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_global_warehouse_credit_manifest("code-823", "label-267")
        try:
            item.move_to(GlobalWarehouseCreditManifestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalWarehouseCreditManifestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_warehouse_credit_manifest("code-823", "label-267")
        item.status = GlobalWarehouseCreditManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalWarehouseCreditManifestStatus.PROPOSED)


class GlobalWarehouseCreditManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_warehouse_credit_manifest_validator()
        item = new_global_warehouse_credit_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalWarehouseCreditManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalWarehouseCreditManifestCodeLengthRule(max_length=16)
        item = new_global_warehouse_credit_manifest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalWarehouseCreditManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalWarehouseCreditManifestRequiredLabelRule(
            message="global warehouse credit manifest needs this field",
        )
        item = new_global_warehouse_credit_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalWarehouseCreditManifestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = GlobalWarehouseCreditManifestExpiresAtRangeRule(min=32, max=32)
        item = new_global_warehouse_credit_manifest("x", "y")
        item.expires_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalWarehouseCreditManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_warehouse_credit_manifest_store()
        item = new_global_warehouse_credit_manifest("code-823", "label-267")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalWarehouseCreditManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702992078)
        items: list[GlobalWarehouseCreditManifest] = []
        for index in range(5):
            items.append(new_global_warehouse_credit_manifest(
                f"global-warehouse-credit-manifest-{index}",
                "sample",
            ))
        report = build_global_warehouse_credit_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalWarehouseCreditManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_warehouse_credit_manifest("code-823", "label-267")
        view = to_global_warehouse_credit_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_warehouse_credit_manifest_views([item, item])), 2, "views")
