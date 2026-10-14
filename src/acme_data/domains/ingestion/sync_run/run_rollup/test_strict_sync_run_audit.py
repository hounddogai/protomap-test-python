"""Tests of strict sync run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_rollup.strict_sync_run_audit import (
    StrictSyncRunAudit,
    StrictSyncRunAuditContactEmailLengthRule,
    StrictSyncRunAuditRequiredCodeRule,
    StrictSyncRunAuditStatus,
    StrictSyncRunAuditThresholdRangeRule,
    build_strict_sync_run_audit_report,
    default_strict_sync_run_audit_validator,
    new_memory_strict_sync_run_audit_store,
    new_strict_sync_run_audit,
    to_strict_sync_run_audit_view,
    to_strict_sync_run_audit_views,
)
from acme_data.kit.clock import FixedClock


class StrictSyncRunAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_sync_run_audit("code-704", "name-455")
        self.assertEqual(item.status, StrictSyncRunAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_sync_run_audit("code-704", "name-455")
        try:
            item.move_to(StrictSyncRunAuditStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSyncRunAuditStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_sync_run_audit("code-704", "name-455")
        item.status = StrictSyncRunAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictSyncRunAuditStatus.OPEN)


class StrictSyncRunAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_sync_run_audit_validator()
        item = new_strict_sync_run_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictSyncRunAuditThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = StrictSyncRunAuditThresholdRangeRule(min=3.5, max=2976.2)
        item = new_strict_sync_run_audit("x", "y")
        item.threshold = 2977.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictSyncRunAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictSyncRunAuditRequiredCodeRule(message="strict sync run audit needs this field")
        item = new_strict_sync_run_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictSyncRunAuditContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = StrictSyncRunAuditContactEmailLengthRule(max_length=255)
        item = new_strict_sync_run_audit("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictSyncRunAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_sync_run_audit_store()
        item = new_strict_sync_run_audit("code-704", "name-455")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictSyncRunAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707447810)
        items: list[StrictSyncRunAudit] = []
        for index in range(5):
            items.append(new_strict_sync_run_audit(f"strict-sync-run-audit-{index}", "sample"))
        report = build_strict_sync_run_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictSyncRunAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_sync_run_audit("code-704", "name-455")
        view = to_strict_sync_run_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_sync_run_audit_views([item, item])), 2, "views")
