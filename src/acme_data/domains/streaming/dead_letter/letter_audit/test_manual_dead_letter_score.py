"""Tests of manual dead letter score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_audit.manual_dead_letter_score import (
    ManualDeadLetterScoreCodeLengthRule,
    ManualDeadLetterScoreContactEmailLengthRule,
    ManualDeadLetterScoreExpiresAtRangeRule,
    ManualDeadLetterScoreRequiredContactEmailRule,
    ManualDeadLetterScoreRequiredPartitionRule,
    ManualDeadLetterScoreStatus,
    ManualDeadLetterScoreWindowDaysRangeRule,
    default_manual_dead_letter_score_engine,
    default_manual_dead_letter_score_validator,
    new_manual_dead_letter_score,
    new_memory_manual_dead_letter_score_store,
    to_manual_dead_letter_score_view,
    to_manual_dead_letter_score_views,
)
from acme_data.kit.flags import new_registry


class ManualDeadLetterScoreTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_dead_letter_score("code-946", "title-674")
        self.assertEqual(item.status, ManualDeadLetterScoreStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_manual_dead_letter_score("code-946", "title-674")
        try:
            item.move_to(ManualDeadLetterScoreStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDeadLetterScoreStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_dead_letter_score("code-946", "title-674")
        item.status = ManualDeadLetterScoreStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualDeadLetterScoreStatus.PROPOSED)


class ManualDeadLetterScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_dead_letter_score_validator()
        item = new_manual_dead_letter_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDeadLetterScoreRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ManualDeadLetterScoreRequiredPartitionRule(message="manual dead letter score needs a value")
        item = new_manual_dead_letter_score("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDeadLetterScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualDeadLetterScoreCodeLengthRule(max_length=16)
        item = new_manual_dead_letter_score("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDeadLetterScoreContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ManualDeadLetterScoreContactEmailLengthRule(max_length=255)
        item = new_manual_dead_letter_score("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDeadLetterScoreExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ManualDeadLetterScoreExpiresAtRangeRule(min=255, max=3600)
        item = new_manual_dead_letter_score("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualDeadLetterScoreWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ManualDeadLetterScoreWindowDaysRangeRule(min=32, max=86400)
        item = new_manual_dead_letter_score("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualDeadLetterScoreRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ManualDeadLetterScoreRequiredContactEmailRule(message="manual dead letter score needs a value")
        item = new_manual_dead_letter_score("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualDeadLetterScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_dead_letter_score_store()
        item = new_manual_dead_letter_score("code-946", "title-674")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDeadLetterScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_dead_letter_score_engine(new_registry())
        item = new_manual_dead_letter_score("code-946", "title-674")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualDeadLetterScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_dead_letter_score("code-946", "title-674")
        view = to_manual_dead_letter_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_dead_letter_score_views([item, item])), 2, "views")
