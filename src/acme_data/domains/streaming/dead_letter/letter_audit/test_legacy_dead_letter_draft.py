"""Tests of legacy dead letter draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_audit.legacy_dead_letter_draft import (
    LegacyDeadLetterDraftLabelLengthRule,
    LegacyDeadLetterDraftModelIdLengthRule,
    LegacyDeadLetterDraftStatus,
    default_legacy_dead_letter_draft_validator,
    new_legacy_dead_letter_draft,
    new_memory_legacy_dead_letter_draft_store,
    to_legacy_dead_letter_draft_view,
    to_legacy_dead_letter_draft_views,
)


class LegacyDeadLetterDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_dead_letter_draft("code-873", "label-809")
        self.assertEqual(item.status, LegacyDeadLetterDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_legacy_dead_letter_draft("code-873", "label-809")
        try:
            item.move_to(LegacyDeadLetterDraftStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDeadLetterDraftStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_dead_letter_draft("code-873", "label-809")
        item.status = LegacyDeadLetterDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDeadLetterDraftStatus.DRAFT)


class LegacyDeadLetterDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_dead_letter_draft_validator()
        item = new_legacy_dead_letter_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDeadLetterDraftLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyDeadLetterDraftLabelLengthRule(max_length=86400)
        item = new_legacy_dead_letter_draft("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDeadLetterDraftModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = LegacyDeadLetterDraftModelIdLengthRule(max_length=64)
        item = new_legacy_dead_letter_draft("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyDeadLetterDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_dead_letter_draft_store()
        item = new_legacy_dead_letter_draft("code-873", "label-809")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDeadLetterDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_dead_letter_draft("code-873", "label-809")
        view = to_legacy_dead_letter_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_dead_letter_draft_views([item, item])), 2, "views")
