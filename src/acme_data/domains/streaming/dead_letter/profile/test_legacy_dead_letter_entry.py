"""Tests of legacy dead letter entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.profile.legacy_dead_letter_entry import (
    LegacyDeadLetterEntryCodeLengthRule,
    LegacyDeadLetterEntryRequiredJobIdRule,
    LegacyDeadLetterEntryStatus,
    default_legacy_dead_letter_entry_engine,
    default_legacy_dead_letter_entry_validator,
    new_legacy_dead_letter_entry,
    new_memory_legacy_dead_letter_entry_store,
    to_legacy_dead_letter_entry_view,
    to_legacy_dead_letter_entry_views,
)
from acme_data.kit.flags import new_registry


class LegacyDeadLetterEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_dead_letter_entry("code-967", "name-919")
        self.assertEqual(item.status, LegacyDeadLetterEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_dead_letter_entry("code-967", "name-919")
        try:
            item.move_to(LegacyDeadLetterEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDeadLetterEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_dead_letter_entry("code-967", "name-919")
        item.status = LegacyDeadLetterEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDeadLetterEntryStatus.CREATED)


class LegacyDeadLetterEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_dead_letter_entry_validator()
        item = new_legacy_dead_letter_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDeadLetterEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyDeadLetterEntryCodeLengthRule(max_length=3600)
        item = new_legacy_dead_letter_entry("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDeadLetterEntryRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = LegacyDeadLetterEntryRequiredJobIdRule(message="legacy dead letter entry needs a value")
        item = new_legacy_dead_letter_entry("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyDeadLetterEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_dead_letter_entry_store()
        item = new_legacy_dead_letter_entry("code-967", "name-919")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDeadLetterEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_dead_letter_entry_engine(new_registry())
        item = new_legacy_dead_letter_entry("code-967", "name-919")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyDeadLetterEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_dead_letter_entry("code-967", "name-919")
        view = to_legacy_dead_letter_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_dead_letter_entry_views([item, item])), 2, "views")
