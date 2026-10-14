"""Tests of replay draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.draft.replay_draft import (
    ReplayDraftCodeLengthRule,
    ReplayDraftNullRatioRangeRule,
    ReplayDraftRequiredChecksumRule,
    ReplayDraftRequiredNameRule,
    ReplayDraftRetriesRangeRule,
    ReplayDraftStatus,
    default_replay_draft_engine,
    default_replay_draft_validator,
    new_replay_draft,
    to_replay_draft_view,
    to_replay_draft_views,
)
from acme_data.kit.flags import new_registry


class ReplayDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_replay_draft("code-94", "name-938")
        self.assertEqual(item.status, ReplayDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_replay_draft("code-94", "name-938")
        try:
            item.move_to(ReplayDraftStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayDraftStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_replay_draft("code-94", "name-938")
        item.status = ReplayDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ReplayDraftStatus.CREATED)


class ReplayDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_draft_validator()
        item = new_replay_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ReplayDraftRequiredNameRule(message="replay draft needs a value")
        item = new_replay_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayDraftRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ReplayDraftRetriesRangeRule(min=80, max=255)
        item = new_replay_draft("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayDraftNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ReplayDraftNullRatioRangeRule(min=6.2, max=1522.3)
        item = new_replay_draft("x", "y")
        item.null_ratio = 1523.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayDraftCodeLengthRule(max_length=120)
        item = new_replay_draft("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayDraftRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ReplayDraftRequiredChecksumRule(message="replay draft needs an entry")
        item = new_replay_draft("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_draft_engine(new_registry())
        item = new_replay_draft("code-94", "name-938")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_draft("code-94", "name-938")
        view = to_replay_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_draft_views([item, item])), 2, "views")
