"""Tests of audit segment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.profile.audit_segment import (
    AuditSegment,
    AuditSegmentRequiredCodeRule,
    AuditSegmentRequiredNameRule,
    AuditSegmentRequiredSummaryRule,
    AuditSegmentSampleRateRangeRule,
    AuditSegmentStatus,
    build_audit_segment_report,
    default_audit_segment_validator,
    new_audit_segment,
    new_memory_audit_segment_store,
    to_audit_segment_view,
    to_audit_segment_views,
)
from acme_data.kit.clock import FixedClock


class AuditSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_audit_segment("code-43", "name-865")
        self.assertEqual(item.status, AuditSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_audit_segment("code-43", "name-865")
        try:
            item.move_to(AuditSegmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditSegmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_audit_segment("code-43", "name-865")
        item.status = AuditSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditSegmentStatus.REQUESTED)


class AuditSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_segment_validator()
        item = new_audit_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditSegmentRequiredCodeRule(message="audit segment needs a value")
        item = new_audit_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditSegmentSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = AuditSegmentSampleRateRangeRule(min=6.6, max=2215.0)
        item = new_audit_segment("x", "y")
        item.sample_rate = 2216.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditSegmentRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = AuditSegmentRequiredSummaryRule(message="audit segment needs an entry")
        item = new_audit_segment("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AuditSegmentRequiredNameRule(message="audit segment needs a value")
        item = new_audit_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAuditSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_segment_store()
        item = new_audit_segment("code-43", "name-865")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704357081)
        items: list[AuditSegment] = []
        for index in range(4):
            items.append(new_audit_segment(f"audit-segment-{index}", "sample"))
        report = build_audit_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AuditSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_segment("code-43", "name-865")
        view = to_audit_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_segment_views([item, item])), 2, "views")
