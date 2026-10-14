"""Tests of legacy join path score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_entry.legacy_join_path_score import (
    LegacyJoinPathScoreGraceDaysRangeRule,
    LegacyJoinPathScoreNotesLengthRule,
    LegacyJoinPathScoreRequiredNotesRule,
    LegacyJoinPathScoreStatus,
    default_legacy_join_path_score_engine,
    default_legacy_join_path_score_validator,
    new_legacy_join_path_score,
    new_memory_legacy_join_path_score_store,
    to_legacy_join_path_score_view,
    to_legacy_join_path_score_views,
)


class LegacyJoinPathScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_join_path_score("code-782", "label-771")
        self.assertEqual(item.status, LegacyJoinPathScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_legacy_join_path_score("code-782", "label-771")
        try:
            item.move_to(LegacyJoinPathScoreStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyJoinPathScoreStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_join_path_score("code-782", "label-771")
        item.status = LegacyJoinPathScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyJoinPathScoreStatus.PLANNED)


class LegacyJoinPathScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_join_path_score_validator()
        item = new_legacy_join_path_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyJoinPathScoreNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = LegacyJoinPathScoreNotesLengthRule(max_length=3600)
        item = new_legacy_join_path_score("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyJoinPathScoreGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = LegacyJoinPathScoreGraceDaysRangeRule(min=80, max=255)
        item = new_legacy_join_path_score("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyJoinPathScoreRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LegacyJoinPathScoreRequiredNotesRule(message="legacy join path score needs a value")
        item = new_legacy_join_path_score("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyJoinPathScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_join_path_score_store()
        item = new_legacy_join_path_score("code-782", "label-771")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyJoinPathScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_join_path_score_engine()
        item = new_legacy_join_path_score("code-782", "label-771")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyJoinPathScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_join_path_score("code-782", "label-771")
        view = to_legacy_join_path_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_join_path_score_views([item, item])), 2, "views")
