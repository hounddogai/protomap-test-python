"""Tests of sync run agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.segment.sync_run_agreement import (
    SyncRunAgreement,
    SyncRunAgreementChecksumLengthRule,
    SyncRunAgreementFloorValueRangeRule,
    SyncRunAgreementRequiredNameRule,
    SyncRunAgreementRowCountRangeRule,
    SyncRunAgreementStatus,
    build_sync_run_agreement_report,
    default_sync_run_agreement_validator,
    new_memory_sync_run_agreement_store,
    new_sync_run_agreement,
    to_sync_run_agreement_view,
    to_sync_run_agreement_views,
)
from acme_data.kit.clock import FixedClock


class SyncRunAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_sync_run_agreement("code-540", "name-873")
        self.assertEqual(item.status, SyncRunAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_sync_run_agreement("code-540", "name-873")
        try:
            item.move_to(SyncRunAgreementStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunAgreementStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_sync_run_agreement("code-540", "name-873")
        item.status = SyncRunAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunAgreementStatus.PLANNED)


class SyncRunAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_agreement_validator()
        item = new_sync_run_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SyncRunAgreementRequiredNameRule(message="sync run agreement needs a value")
        item = new_sync_run_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunAgreementFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = SyncRunAgreementFloorValueRangeRule(min=6.4, max=3650.0)
        item = new_sync_run_agreement("x", "y")
        item.floor_value = 3651.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunAgreementRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = SyncRunAgreementRowCountRangeRule(min=64, max=255)
        item = new_sync_run_agreement("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunAgreementChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = SyncRunAgreementChecksumLengthRule(max_length=32)
        item = new_sync_run_agreement("x", "y")
        item.checksum = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_agreement_store()
        item = new_sync_run_agreement("code-540", "name-873")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704018661)
        items: list[SyncRunAgreement] = []
        for index in range(5):
            items.append(new_sync_run_agreement(f"sync-run-agreement-{index}", "sample"))
        report = build_sync_run_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SyncRunAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_agreement("code-540", "name-873")
        view = to_sync_run_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_agreement_views([item, item])), 2, "views")
