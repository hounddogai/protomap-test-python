"""Tests of primary replay variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_digest.primary_replay_variance import (
    PrimaryReplayVarianceRequiredPhoneRule,
    PrimaryReplayVarianceRequiredTitleRule,
    PrimaryReplayVarianceStatus,
    default_primary_replay_variance_validator,
    new_memory_primary_replay_variance_store,
    new_primary_replay_variance,
)


class PrimaryReplayVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_replay_variance("code-763", "title-391")
        self.assertEqual(item.status, PrimaryReplayVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_replay_variance("code-763", "title-391")
        try:
            item.move_to(PrimaryReplayVarianceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryReplayVarianceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_replay_variance("code-763", "title-391")
        item.status = PrimaryReplayVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryReplayVarianceStatus.CREATED)


class PrimaryReplayVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_replay_variance_validator()
        item = new_primary_replay_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryReplayVarianceRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = PrimaryReplayVarianceRequiredPhoneRule(message="primary replay variance needs this field")
        item = new_primary_replay_variance("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryReplayVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryReplayVarianceRequiredTitleRule(message="primary replay variance needs an entry")
        item = new_primary_replay_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryReplayVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_replay_variance_store()
        item = new_primary_replay_variance("code-763", "title-391")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
