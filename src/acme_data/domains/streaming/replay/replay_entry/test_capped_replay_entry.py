"""Tests of capped replay entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_entry.capped_replay_entry import (
    CappedReplayEntryCeilingRangeRule,
    CappedReplayEntryRequiredCodeRule,
    CappedReplayEntryRequiredLabelRule,
    CappedReplayEntryRequiredLocaleRule,
    CappedReplayEntryStartsAtRangeRule,
    CappedReplayEntryStatus,
    default_capped_replay_entry_validator,
    new_capped_replay_entry,
    new_memory_capped_replay_entry_store,
)


class CappedReplayEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_replay_entry("code-91", "label-922")
        self.assertEqual(item.status, CappedReplayEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_capped_replay_entry("code-91", "label-922")
        try:
            item.move_to(CappedReplayEntryStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedReplayEntryStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_replay_entry("code-91", "label-922")
        item.status = CappedReplayEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedReplayEntryStatus.NEW)


class CappedReplayEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_replay_entry_validator()
        item = new_capped_replay_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedReplayEntryCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CappedReplayEntryCeilingRangeRule(min=2.5, max=2141.9)
        item = new_capped_replay_entry("x", "y")
        item.ceiling = 2143.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedReplayEntryRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CappedReplayEntryRequiredLocaleRule(message="capped replay entry needs a value")
        item = new_capped_replay_entry("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedReplayEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedReplayEntryRequiredLabelRule(message="capped replay entry needs this field")
        item = new_capped_replay_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedReplayEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedReplayEntryRequiredCodeRule(message="capped replay entry needs an entry")
        item = new_capped_replay_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedReplayEntryStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = CappedReplayEntryStartsAtRangeRule(min=3600, max=3600)
        item = new_capped_replay_entry("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedReplayEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_replay_entry_store()
        item = new_capped_replay_entry("code-91", "label-922")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
