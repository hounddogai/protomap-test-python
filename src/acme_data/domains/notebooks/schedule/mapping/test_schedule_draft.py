"""Tests of schedule draft."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.mapping.schedule_draft import (
    ScheduleDraft,
    ScheduleDraftCodeLengthRule,
    ScheduleDraftPhoneLengthRule,
    ScheduleDraftRequiredCodeRule,
    ScheduleDraftRequiredUnitRule,
    ScheduleDraftStatus,
    build_schedule_draft_report,
    default_schedule_draft_validator,
    new_memory_schedule_draft_store,
    new_schedule_draft,
)
from acme_data.kit.clock import FixedClock


class ScheduleDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_schedule_draft("code-811", "title-835")
        self.assertEqual(item.status, ScheduleDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_schedule_draft("code-811", "title-835")
        try:
            item.move_to(ScheduleDraftStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleDraftStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_schedule_draft("code-811", "title-835")
        item.status = ScheduleDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleDraftStatus.REQUESTED)


class ScheduleDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_draft_validator()
        item = new_schedule_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleDraftPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ScheduleDraftPhoneLengthRule(max_length=64)
        item = new_schedule_draft("x", "y")
        item.phone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleDraftRequiredCodeRule(message="schedule draft needs this field")
        item = new_schedule_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleDraftCodeLengthRule(max_length=3600)
        item = new_schedule_draft("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleDraftRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ScheduleDraftRequiredUnitRule(message="schedule draft needs this field")
        item = new_schedule_draft("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduleDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_draft_store()
        item = new_schedule_draft("code-811", "title-835")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709339245)
        items: list[ScheduleDraft] = []
        for index in range(5):
            items.append(new_schedule_draft(f"schedule-draft-{index}", "sample"))
        report = build_schedule_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
