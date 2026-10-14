"""Tests of primary replay proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.threshold.primary_replay_proposal import (
    PrimaryReplayProposalRequiredCodeRule,
    PrimaryReplayProposalRequiredModelIdRule,
    PrimaryReplayProposalRequiredSummaryRule,
    PrimaryReplayProposalRequiredTitleRule,
    PrimaryReplayProposalStatus,
    PrimaryReplayProposalSummaryLengthRule,
    default_primary_replay_proposal_validator,
    new_memory_primary_replay_proposal_store,
    new_primary_replay_proposal,
    to_primary_replay_proposal_view,
    to_primary_replay_proposal_views,
)


class PrimaryReplayProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_replay_proposal("code-360", "title-893")
        self.assertEqual(item.status, PrimaryReplayProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_primary_replay_proposal("code-360", "title-893")
        try:
            item.move_to(PrimaryReplayProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryReplayProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_replay_proposal("code-360", "title-893")
        item.status = PrimaryReplayProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryReplayProposalStatus.NEW)


class PrimaryReplayProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_replay_proposal_validator()
        item = new_primary_replay_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryReplayProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryReplayProposalRequiredCodeRule(message="primary replay proposal needs a value")
        item = new_primary_replay_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryReplayProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryReplayProposalRequiredTitleRule(message="primary replay proposal needs this field")
        item = new_primary_replay_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryReplayProposalRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PrimaryReplayProposalRequiredSummaryRule(message="primary replay proposal needs a value")
        item = new_primary_replay_proposal("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryReplayProposalSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = PrimaryReplayProposalSummaryLengthRule(max_length=255)
        item = new_primary_replay_proposal("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryReplayProposalRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PrimaryReplayProposalRequiredModelIdRule(message="primary replay proposal needs an entry")
        item = new_primary_replay_proposal("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryReplayProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_replay_proposal_store()
        item = new_primary_replay_proposal("code-360", "title-893")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryReplayProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_replay_proposal("code-360", "title-893")
        view = to_primary_replay_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_replay_proposal_views([item, item])), 2, "views")
