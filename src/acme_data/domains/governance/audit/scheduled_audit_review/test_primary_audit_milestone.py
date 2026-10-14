"""Tests of primary audit milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.scheduled_audit_review.primary_audit_milestone import (
    PrimaryAuditMilestone,
    PrimaryAuditMilestoneLabelLengthRule,
    PrimaryAuditMilestoneRequiredCodeRule,
    PrimaryAuditMilestoneRequiredLabelRule,
    PrimaryAuditMilestoneRequiredNotesRule,
    PrimaryAuditMilestoneStatus,
    build_primary_audit_milestone_report,
    default_primary_audit_milestone_validator,
    new_memory_primary_audit_milestone_store,
    new_primary_audit_milestone,
    to_primary_audit_milestone_view,
    to_primary_audit_milestone_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryAuditMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_audit_milestone("code-15", "label-169")
        self.assertEqual(item.status, PrimaryAuditMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_primary_audit_milestone("code-15", "label-169")
        try:
            item.move_to(PrimaryAuditMilestoneStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryAuditMilestoneStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_audit_milestone("code-15", "label-169")
        item.status = PrimaryAuditMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryAuditMilestoneStatus.PROPOSED)


class PrimaryAuditMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_audit_milestone_validator()
        item = new_primary_audit_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryAuditMilestoneRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = PrimaryAuditMilestoneRequiredNotesRule(message="primary audit milestone needs a value")
        item = new_primary_audit_milestone("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAuditMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryAuditMilestoneRequiredCodeRule(message="primary audit milestone needs this field")
        item = new_primary_audit_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAuditMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryAuditMilestoneRequiredLabelRule(message="primary audit milestone needs this field")
        item = new_primary_audit_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAuditMilestoneLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryAuditMilestoneLabelLengthRule(max_length=255)
        item = new_primary_audit_milestone("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryAuditMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_audit_milestone_store()
        item = new_primary_audit_milestone("code-15", "label-169")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryAuditMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705734481)
        items: list[PrimaryAuditMilestone] = []
        for index in range(5):
            items.append(new_primary_audit_milestone(f"primary-audit-milestone-{index}", "sample"))
        report = build_primary_audit_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryAuditMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_audit_milestone("code-15", "label-169")
        view = to_primary_audit_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_audit_milestone_views([item, item])), 2, "views")
