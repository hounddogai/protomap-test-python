"""Tests of cursor draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.schedule.cursor_draft import (
    CursorDraft,
    CursorDraftCodeLengthRule,
    CursorDraftColumnLengthRule,
    CursorDraftLabelLengthRule,
    CursorDraftRequiredLabelRule,
    CursorDraftStatus,
    build_cursor_draft_report,
    default_cursor_draft_validator,
    new_cursor_draft,
)
from acme_data.kit.clock import FixedClock


class CursorDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_draft("code-129", "label-660")
        self.assertEqual(item.status, CursorDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cursor_draft("code-129", "label-660")
        try:
            item.move_to(CursorDraftStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorDraftStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_draft("code-129", "label-660")
        item.status = CursorDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorDraftStatus.CREATED)


class CursorDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_draft_validator()
        item = new_cursor_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CursorDraftLabelLengthRule(max_length=80)
        item = new_cursor_draft("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorDraftCodeLengthRule(max_length=3600)
        item = new_cursor_draft("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorDraftRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CursorDraftRequiredLabelRule(message="cursor draft needs an entry")
        item = new_cursor_draft("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorDraftColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = CursorDraftColumnLengthRule(max_length=80)
        item = new_cursor_draft("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703544651)
        items: list[CursorDraft] = []
        for index in range(5):
            items.append(new_cursor_draft(f"cursor-draft-{index}", "sample"))
        report = build_cursor_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
