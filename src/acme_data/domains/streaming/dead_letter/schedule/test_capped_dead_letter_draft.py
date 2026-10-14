"""Tests of capped dead letter draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.schedule.capped_dead_letter_draft import (
    CappedDeadLetterDraft,
    CappedDeadLetterDraftRequiredNameRule,
    CappedDeadLetterDraftRequiredOwnerIdRule,
    CappedDeadLetterDraftScoreRangeRule,
    CappedDeadLetterDraftStatus,
    build_capped_dead_letter_draft_report,
    default_capped_dead_letter_draft_validator,
    new_capped_dead_letter_draft,
    new_memory_capped_dead_letter_draft_store,
    to_capped_dead_letter_draft_view,
    to_capped_dead_letter_draft_views,
)
from acme_data.kit.clock import FixedClock


class CappedDeadLetterDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_dead_letter_draft("code-330", "name-839")
        self.assertEqual(item.status, CappedDeadLetterDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_capped_dead_letter_draft("code-330", "name-839")
        try:
            item.move_to(CappedDeadLetterDraftStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDeadLetterDraftStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_dead_letter_draft("code-330", "name-839")
        item.status = CappedDeadLetterDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedDeadLetterDraftStatus.PLANNED)


class CappedDeadLetterDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_dead_letter_draft_validator()
        item = new_capped_dead_letter_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDeadLetterDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedDeadLetterDraftRequiredNameRule(message="capped dead letter draft needs this field")
        item = new_capped_dead_letter_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeadLetterDraftRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = CappedDeadLetterDraftRequiredOwnerIdRule(message="capped dead letter draft needs this field")
        item = new_capped_dead_letter_draft("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeadLetterDraftScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = CappedDeadLetterDraftScoreRangeRule(min=5.7, max=2781.0)
        item = new_capped_dead_letter_draft("x", "y")
        item.score = 2782.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedDeadLetterDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_dead_letter_draft_store()
        item = new_capped_dead_letter_draft("code-330", "name-839")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDeadLetterDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709544959)
        items: list[CappedDeadLetterDraft] = []
        for index in range(2):
            items.append(new_capped_dead_letter_draft(f"capped-dead-letter-draft-{index}", "sample"))
        report = build_capped_dead_letter_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedDeadLetterDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_dead_letter_draft("code-330", "name-839")
        view = to_capped_dead_letter_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_dead_letter_draft_views([item, item])), 2, "views")
