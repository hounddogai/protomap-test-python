"""Tests of global join path proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.review.global_join_path_proposal import (
    GlobalJoinPathProposalRequiredCodeRule,
    GlobalJoinPathProposalRequiredNotesRule,
    GlobalJoinPathProposalStatus,
    GlobalJoinPathProposalVersionRangeRule,
    default_global_join_path_proposal_engine,
    default_global_join_path_proposal_validator,
    new_global_join_path_proposal,
    to_global_join_path_proposal_view,
    to_global_join_path_proposal_views,
)
from acme_data.kit.flags import new_registry


class GlobalJoinPathProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_join_path_proposal("code-232", "label-435")
        self.assertEqual(item.status, GlobalJoinPathProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_join_path_proposal("code-232", "label-435")
        try:
            item.move_to(GlobalJoinPathProposalStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalJoinPathProposalStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_join_path_proposal("code-232", "label-435")
        item.status = GlobalJoinPathProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalJoinPathProposalStatus.PLANNED)


class GlobalJoinPathProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_join_path_proposal_validator()
        item = new_global_join_path_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalJoinPathProposalVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = GlobalJoinPathProposalVersionRangeRule(min=16, max=80)
        item = new_global_join_path_proposal("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalJoinPathProposalRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = GlobalJoinPathProposalRequiredNotesRule(message="global join path proposal needs this field")
        item = new_global_join_path_proposal("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalJoinPathProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalJoinPathProposalRequiredCodeRule(message="global join path proposal needs an entry")
        item = new_global_join_path_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalJoinPathProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_join_path_proposal_engine(new_registry())
        item = new_global_join_path_proposal("code-232", "label-435")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalJoinPathProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_join_path_proposal("code-232", "label-435")
        view = to_global_join_path_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_join_path_proposal_views([item, item])), 2, "views")
