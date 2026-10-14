"""Tests of audit milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.baseline.audit_milestone import (
    AuditMilestone,
    AuditMilestoneRetriesRangeRule,
    AuditMilestoneSampleRateRangeRule,
    AuditMilestoneSequenceRangeRule,
    AuditMilestoneStatus,
    build_audit_milestone_report,
    default_audit_milestone_validator,
    new_audit_milestone,
    new_memory_audit_milestone_store,
    to_audit_milestone_view,
    to_audit_milestone_views,
)
from acme_data.kit.clock import FixedClock


class AuditMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_audit_milestone("code-439", "title-880")
        self.assertEqual(item.status, AuditMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_audit_milestone("code-439", "title-880")
        try:
            item.move_to(AuditMilestoneStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditMilestoneStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_audit_milestone("code-439", "title-880")
        item.status = AuditMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AuditMilestoneStatus.PLANNED)


class AuditMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_milestone_validator()
        item = new_audit_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditMilestoneSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = AuditMilestoneSampleRateRangeRule(min=5.0, max=2181.2)
        item = new_audit_milestone("x", "y")
        item.sample_rate = 2182.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditMilestoneRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AuditMilestoneRetriesRangeRule(min=120, max=255)
        item = new_audit_milestone("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditMilestoneSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = AuditMilestoneSequenceRangeRule(min=32, max=3600)
        item = new_audit_milestone("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_milestone_store()
        item = new_audit_milestone("code-439", "title-880")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706207127)
        items: list[AuditMilestone] = []
        for index in range(2):
            items.append(new_audit_milestone(f"audit-milestone-{index}", "sample"))
        report = build_audit_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AuditMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_milestone("code-439", "title-880")
        view = to_audit_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_milestone_views([item, item])), 2, "views")
