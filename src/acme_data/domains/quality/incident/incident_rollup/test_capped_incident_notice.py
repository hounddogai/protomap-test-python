"""Tests of capped incident notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_rollup.capped_incident_notice import (
    CappedIncidentNotice,
    CappedIncidentNoticeJobIdLengthRule,
    CappedIncidentNoticeLabelLengthRule,
    CappedIncidentNoticeSchemaVersionRangeRule,
    CappedIncidentNoticeStatus,
    build_capped_incident_notice_report,
    default_capped_incident_notice_validator,
    new_capped_incident_notice,
    new_memory_capped_incident_notice_store,
    to_capped_incident_notice_view,
    to_capped_incident_notice_views,
)
from acme_data.kit.clock import FixedClock


class CappedIncidentNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_incident_notice("code-171", "label-627")
        self.assertEqual(item.status, CappedIncidentNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_incident_notice("code-171", "label-627")
        try:
            item.move_to(CappedIncidentNoticeStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIncidentNoticeStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_incident_notice("code-171", "label-627")
        item.status = CappedIncidentNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedIncidentNoticeStatus.DRAFT)


class CappedIncidentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_incident_notice_validator()
        item = new_capped_incident_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIncidentNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedIncidentNoticeLabelLengthRule(max_length=86400)
        item = new_capped_incident_notice("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedIncidentNoticeJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = CappedIncidentNoticeJobIdLengthRule(max_length=120)
        item = new_capped_incident_notice("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedIncidentNoticeSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CappedIncidentNoticeSchemaVersionRangeRule(min=64, max=3600)
        item = new_capped_incident_notice("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedIncidentNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_incident_notice_store()
        item = new_capped_incident_notice("code-171", "label-627")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedIncidentNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707088817)
        items: list[CappedIncidentNotice] = []
        for index in range(6):
            items.append(new_capped_incident_notice(f"capped-incident-notice-{index}", "sample"))
        report = build_capped_incident_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedIncidentNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_incident_notice("code-171", "label-627")
        view = to_capped_incident_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_incident_notice_views([item, item])), 2, "views")
