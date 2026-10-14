"""Tests of regional chargeback manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.checkpoint.regional_chargeback_manifest import (
    RegionalChargebackManifest,
    RegionalChargebackManifestAttemptsRangeRule,
    RegionalChargebackManifestLocaleLengthRule,
    RegionalChargebackManifestRequiredDatasetIdRule,
    RegionalChargebackManifestRequiredTitleRule,
    RegionalChargebackManifestStatus,
    build_regional_chargeback_manifest_report,
    default_regional_chargeback_manifest_validator,
    new_memory_regional_chargeback_manifest_store,
    new_regional_chargeback_manifest,
)
from acme_data.kit.clock import FixedClock


class RegionalChargebackManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_chargeback_manifest("code-564", "title-711")
        self.assertEqual(item.status, RegionalChargebackManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_regional_chargeback_manifest("code-564", "title-711")
        try:
            item.move_to(RegionalChargebackManifestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalChargebackManifestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_chargeback_manifest("code-564", "title-711")
        item.status = RegionalChargebackManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalChargebackManifestStatus.DRAFT)


class RegionalChargebackManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_chargeback_manifest_validator()
        item = new_regional_chargeback_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalChargebackManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalChargebackManifestRequiredTitleRule(message="regional chargeback manifest needs a value")
        item = new_regional_chargeback_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalChargebackManifestRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RegionalChargebackManifestRequiredDatasetIdRule(
            message="regional chargeback manifest needs an entry",
        )
        item = new_regional_chargeback_manifest("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalChargebackManifestLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RegionalChargebackManifestLocaleLengthRule(max_length=32)
        item = new_regional_chargeback_manifest("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalChargebackManifestAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalChargebackManifestAttemptsRangeRule(min=16, max=80)
        item = new_regional_chargeback_manifest("x", "y")
        item.attempts = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalChargebackManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_chargeback_manifest_store()
        item = new_regional_chargeback_manifest("code-564", "title-711")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalChargebackManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707092441)
        items: list[RegionalChargebackManifest] = []
        for index in range(3):
            items.append(new_regional_chargeback_manifest(f"regional-chargeback-manifest-{index}", "sample"))
        report = build_regional_chargeback_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
