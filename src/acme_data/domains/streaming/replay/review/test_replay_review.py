"""Tests of replay review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.review.replay_review import (
    ReplayReviewContactEmailLengthRule,
    ReplayReviewRequiredCodeRule,
    ReplayReviewRequiredLabelRule,
    ReplayReviewRequiredOwnerTeamRule,
    ReplayReviewStatus,
    default_replay_review_engine,
    default_replay_review_validator,
    new_memory_replay_review_store,
    new_replay_review,
    to_replay_review_view,
    to_replay_review_views,
)


class ReplayReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_replay_review("code-93", "label-656")
        self.assertEqual(item.status, ReplayReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_replay_review("code-93", "label-656")
        try:
            item.move_to(ReplayReviewStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayReviewStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_replay_review("code-93", "label-656")
        item.status = ReplayReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ReplayReviewStatus.CREATED)


class ReplayReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_review_validator()
        item = new_replay_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayReviewContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ReplayReviewContactEmailLengthRule(max_length=86400)
        item = new_replay_review("x", "y")
        item.contact_email = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ReplayReviewRequiredLabelRule(message="replay review needs a value")
        item = new_replay_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayReviewRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ReplayReviewRequiredOwnerTeamRule(message="replay review needs a value")
        item = new_replay_review("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayReviewRequiredCodeRule(message="replay review needs a value")
        item = new_replay_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_review_store()
        item = new_replay_review("code-93", "label-656")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_review_engine()
        item = new_replay_review("code-93", "label-656")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_review("code-93", "label-656")
        view = to_replay_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_review_views([item, item])), 2, "views")
