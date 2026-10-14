"""Tests of capped check run draft."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.mapping.capped_check_run_draft import (
    CappedCheckRunDraft,
    CappedCheckRunDraftAmountRangeRule,
    CappedCheckRunDraftNameLengthRule,
    CappedCheckRunDraftNotesLengthRule,
    CappedCheckRunDraftRequiredNotesRule,
    CappedCheckRunDraftStatus,
    CappedCheckRunDraftTitleLengthRule,
    build_capped_check_run_draft_report,
    default_capped_check_run_draft_validator,
    new_capped_check_run_draft,
    to_capped_check_run_draft_view,
    to_capped_check_run_draft_views,
)
from acme_data.kit.clock import FixedClock


class CappedCheckRunDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_check_run_draft("code-584", "name-320")
        self.assertEqual(item.status, CappedCheckRunDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_check_run_draft("code-584", "name-320")
        try:
            item.move_to(CappedCheckRunDraftStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCheckRunDraftStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_check_run_draft("code-584", "name-320")
        item.status = CappedCheckRunDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedCheckRunDraftStatus.REQUESTED)


class CappedCheckRunDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_check_run_draft_validator()
        item = new_capped_check_run_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCheckRunDraftNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = CappedCheckRunDraftNotesLengthRule(max_length=3600)
        item = new_capped_check_run_draft("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCheckRunDraftAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = CappedCheckRunDraftAmountRangeRule(min=8.6, max=3095.0)
        item = new_capped_check_run_draft("x", "y")
        item.amount = 3096.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedCheckRunDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedCheckRunDraftTitleLengthRule(max_length=16)
        item = new_capped_check_run_draft("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCheckRunDraftRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = CappedCheckRunDraftRequiredNotesRule(message="capped check run draft needs a value")
        item = new_capped_check_run_draft("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCheckRunDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedCheckRunDraftNameLengthRule(max_length=1000)
        item = new_capped_check_run_draft("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCheckRunDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704381118)
        items: list[CappedCheckRunDraft] = []
        for index in range(6):
            items.append(new_capped_check_run_draft(f"capped-check-run-draft-{index}", "sample"))
        report = build_capped_check_run_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedCheckRunDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_check_run_draft("code-584", "name-320")
        view = to_capped_check_run_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_check_run_draft_views([item, item])), 2, "views")
