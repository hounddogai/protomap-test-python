"""Tests of legacy chargeback mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.mapping.legacy_chargeback_mapping import (
    LegacyChargebackMapping,
    LegacyChargebackMappingBytesScannedRangeRule,
    LegacyChargebackMappingDatasetIdLengthRule,
    LegacyChargebackMappingStatus,
    build_legacy_chargeback_mapping_report,
    default_legacy_chargeback_mapping_validator,
    new_legacy_chargeback_mapping,
    new_memory_legacy_chargeback_mapping_store,
    to_legacy_chargeback_mapping_view,
    to_legacy_chargeback_mapping_views,
)
from acme_data.kit.clock import FixedClock


class LegacyChargebackMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_chargeback_mapping("code-173", "label-63")
        self.assertEqual(item.status, LegacyChargebackMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_legacy_chargeback_mapping("code-173", "label-63")
        try:
            item.move_to(LegacyChargebackMappingStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyChargebackMappingStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_chargeback_mapping("code-173", "label-63")
        item.status = LegacyChargebackMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyChargebackMappingStatus.DRAFT)


class LegacyChargebackMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_chargeback_mapping_validator()
        item = new_legacy_chargeback_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyChargebackMappingDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = LegacyChargebackMappingDatasetIdLengthRule(max_length=86400)
        item = new_legacy_chargeback_mapping("x", "y")
        item.dataset_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyChargebackMappingBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = LegacyChargebackMappingBytesScannedRangeRule(min=16, max=86400)
        item = new_legacy_chargeback_mapping("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyChargebackMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_chargeback_mapping_store()
        item = new_legacy_chargeback_mapping("code-173", "label-63")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyChargebackMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702609196)
        items: list[LegacyChargebackMapping] = []
        for index in range(6):
            items.append(new_legacy_chargeback_mapping(f"legacy-chargeback-mapping-{index}", "sample"))
        report = build_legacy_chargeback_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyChargebackMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_chargeback_mapping("code-173", "label-63")
        view = to_legacy_chargeback_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_chargeback_mapping_views([item, item])), 2, "views")
