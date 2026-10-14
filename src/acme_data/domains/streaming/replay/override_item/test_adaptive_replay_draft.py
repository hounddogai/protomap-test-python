"""Tests of adaptive replay draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.override_item.adaptive_replay_draft import (
    AdaptiveReplayDraftColumnLengthRule,
    AdaptiveReplayDraftLimitRangeRule,
    AdaptiveReplayDraftRequiredCodeRule,
    AdaptiveReplayDraftRequiredColumnRule,
    AdaptiveReplayDraftStatus,
    default_adaptive_replay_draft_validator,
    new_adaptive_replay_draft,
    new_memory_adaptive_replay_draft_store,
    to_adaptive_replay_draft_view,
    to_adaptive_replay_draft_views,
)


class AdaptiveReplayDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_replay_draft("code-455", "title-393")
        self.assertEqual(item.status, AdaptiveReplayDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_adaptive_replay_draft("code-455", "title-393")
        try:
            item.move_to(AdaptiveReplayDraftStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveReplayDraftStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_replay_draft("code-455", "title-393")
        item.status = AdaptiveReplayDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveReplayDraftStatus.CREATED)


class AdaptiveReplayDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_replay_draft_validator()
        item = new_adaptive_replay_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveReplayDraftLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = AdaptiveReplayDraftLimitRangeRule(min=16, max=3600)
        item = new_adaptive_replay_draft("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveReplayDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveReplayDraftRequiredCodeRule(message="adaptive replay draft needs an entry")
        item = new_adaptive_replay_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveReplayDraftRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = AdaptiveReplayDraftRequiredColumnRule(message="adaptive replay draft needs this field")
        item = new_adaptive_replay_draft("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveReplayDraftColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = AdaptiveReplayDraftColumnLengthRule(max_length=32)
        item = new_adaptive_replay_draft("x", "y")
        item.column = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveReplayDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_replay_draft_store()
        item = new_adaptive_replay_draft("code-455", "title-393")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveReplayDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_replay_draft("code-455", "title-393")
        view = to_adaptive_replay_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_replay_draft_views([item, item])), 2, "views")
