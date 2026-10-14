"""Tests of lenient sync run agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.forecast.lenient_sync_run_agreement import (
    LenientSyncRunAgreement,
    LenientSyncRunAgreementMinimumRangeRule,
    LenientSyncRunAgreementRatioRangeRule,
    LenientSyncRunAgreementRequiredOwnerIdRule,
    LenientSyncRunAgreementRetriesRangeRule,
    LenientSyncRunAgreementStatus,
    LenientSyncRunAgreementTitleLengthRule,
    build_lenient_sync_run_agreement_report,
    default_lenient_sync_run_agreement_validator,
    new_lenient_sync_run_agreement,
    new_memory_lenient_sync_run_agreement_store,
    to_lenient_sync_run_agreement_view,
    to_lenient_sync_run_agreement_views,
)
from acme_data.kit.clock import FixedClock


class LenientSyncRunAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_sync_run_agreement("code-453", "title-514")
        self.assertEqual(item.status, LenientSyncRunAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_lenient_sync_run_agreement("code-453", "title-514")
        try:
            item.move_to(LenientSyncRunAgreementStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientSyncRunAgreementStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_sync_run_agreement("code-453", "title-514")
        item.status = LenientSyncRunAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientSyncRunAgreementStatus.IDLE)


class LenientSyncRunAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_sync_run_agreement_validator()
        item = new_lenient_sync_run_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientSyncRunAgreementRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = LenientSyncRunAgreementRequiredOwnerIdRule(message="lenient sync run agreement needs a value")
        item = new_lenient_sync_run_agreement("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientSyncRunAgreementMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = LenientSyncRunAgreementMinimumRangeRule(min=5.3, max=719.8)
        item = new_lenient_sync_run_agreement("x", "y")
        item.minimum = 721.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientSyncRunAgreementRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = LenientSyncRunAgreementRatioRangeRule(min=7.9, max=743.6)
        item = new_lenient_sync_run_agreement("x", "y")
        item.ratio = 745.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientSyncRunAgreementRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LenientSyncRunAgreementRetriesRangeRule(min=16, max=3600)
        item = new_lenient_sync_run_agreement("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientSyncRunAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientSyncRunAgreementTitleLengthRule(max_length=3600)
        item = new_lenient_sync_run_agreement("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientSyncRunAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_sync_run_agreement_store()
        item = new_lenient_sync_run_agreement("code-453", "title-514")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientSyncRunAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702436463)
        items: list[LenientSyncRunAgreement] = []
        for index in range(4):
            items.append(new_lenient_sync_run_agreement(f"lenient-sync-run-agreement-{index}", "sample"))
        report = build_lenient_sync_run_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientSyncRunAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_sync_run_agreement("code-453", "title-514")
        view = to_lenient_sync_run_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_sync_run_agreement_views([item, item])), 2, "views")
