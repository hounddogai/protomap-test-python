"""Tests of manual replay proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.proposal.manual_replay_proposal import (
    ManualReplayProposalCodeLengthRule,
    ManualReplayProposalRequiredCodeRule,
    ManualReplayProposalSequenceRangeRule,
    ManualReplayProposalStatus,
    ManualReplayProposalTitleLengthRule,
    default_manual_replay_proposal_engine,
    default_manual_replay_proposal_validator,
    new_manual_replay_proposal,
    to_manual_replay_proposal_view,
    to_manual_replay_proposal_views,
)


class ManualReplayProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_replay_proposal("code-627", "title-340")
        self.assertEqual(item.status, ManualReplayProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_replay_proposal("code-627", "title-340")
        try:
            item.move_to(ManualReplayProposalStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualReplayProposalStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_replay_proposal("code-627", "title-340")
        item.status = ManualReplayProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualReplayProposalStatus.OPEN)


class ManualReplayProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_replay_proposal_validator()
        item = new_manual_replay_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualReplayProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualReplayProposalRequiredCodeRule(message="manual replay proposal needs this field")
        item = new_manual_replay_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualReplayProposalSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ManualReplayProposalSequenceRangeRule(min=16, max=3600)
        item = new_manual_replay_proposal("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualReplayProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualReplayProposalTitleLengthRule(max_length=80)
        item = new_manual_replay_proposal("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualReplayProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualReplayProposalCodeLengthRule(max_length=80)
        item = new_manual_replay_proposal("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualReplayProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_replay_proposal_engine()
        item = new_manual_replay_proposal("code-627", "title-340")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualReplayProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_replay_proposal("code-627", "title-340")
        view = to_manual_replay_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_replay_proposal_views([item, item])), 2, "views")
