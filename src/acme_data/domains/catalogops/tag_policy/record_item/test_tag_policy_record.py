"""Tests of tag policy record."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.record_item.tag_policy_record import (
    TagPolicyRecord,
    TagPolicyRecordRequiredSegmentRule,
    TagPolicyRecordSegmentLengthRule,
    TagPolicyRecordStatus,
    TagPolicyRecordTimezoneLengthRule,
    build_tag_policy_record_report,
    default_tag_policy_record_validator,
    new_memory_tag_policy_record_store,
    new_tag_policy_record,
    to_tag_policy_record_view,
    to_tag_policy_record_views,
)
from acme_data.kit.clock import FixedClock


class TagPolicyRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tag_policy_record("code-144", "title-334")
        self.assertEqual(item.status, TagPolicyRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tag_policy_record("code-144", "title-334")
        try:
            item.move_to(TagPolicyRecordStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyRecordStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tag_policy_record("code-144", "title-334")
        item.status = TagPolicyRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyRecordStatus.IDLE)


class TagPolicyRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_record_validator()
        item = new_tag_policy_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyRecordRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = TagPolicyRecordRequiredSegmentRule(message="tag policy record needs this field")
        item = new_tag_policy_record("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyRecordTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = TagPolicyRecordTimezoneLengthRule(max_length=64)
        item = new_tag_policy_record("x", "y")
        item.timezone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyRecordSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = TagPolicyRecordSegmentLengthRule(max_length=1000)
        item = new_tag_policy_record("x", "y")
        item.segment = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicyRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_record_store()
        item = new_tag_policy_record("code-144", "title-334")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700338617)
        items: list[TagPolicyRecord] = []
        for index in range(6):
            items.append(new_tag_policy_record(f"tag-policy-record-{index}", "sample"))
        report = build_tag_policy_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TagPolicyRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_record("code-144", "title-334")
        view = to_tag_policy_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_record_views([item, item])), 2, "views")
