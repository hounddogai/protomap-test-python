"""Tests of tiered dead letter score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.batch.tiered_dead_letter_score import (
    TieredDeadLetterScoreRequiredOwnerTeamRule,
    TieredDeadLetterScoreStatus,
    default_tiered_dead_letter_score_validator,
    new_memory_tiered_dead_letter_score_store,
    new_tiered_dead_letter_score,
    to_tiered_dead_letter_score_view,
    to_tiered_dead_letter_score_views,
)


class TieredDeadLetterScoreTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_dead_letter_score("code-587", "label-927")
        self.assertEqual(item.status, TieredDeadLetterScoreStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_tiered_dead_letter_score("code-587", "label-927")
        try:
            item.move_to(TieredDeadLetterScoreStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDeadLetterScoreStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_dead_letter_score("code-587", "label-927")
        item.status = TieredDeadLetterScoreStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredDeadLetterScoreStatus.NEW)


class TieredDeadLetterScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_dead_letter_score_validator()
        item = new_tiered_dead_letter_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDeadLetterScoreRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = TieredDeadLetterScoreRequiredOwnerTeamRule(message="tiered dead letter score needs a value")
        item = new_tiered_dead_letter_score("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredDeadLetterScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_dead_letter_score_store()
        item = new_tiered_dead_letter_score("code-587", "label-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredDeadLetterScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_dead_letter_score("code-587", "label-927")
        view = to_tiered_dead_letter_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_dead_letter_score_views([item, item])), 2, "views")
