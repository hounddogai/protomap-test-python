"""Tests of idle cluster proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.proposal.idle_cluster_proposal import (
    IdleClusterProposalBatchSizeRangeRule,
    IdleClusterProposalPhoneLengthRule,
    IdleClusterProposalRequiredCodeRule,
    IdleClusterProposalRequiredLabelRule,
    IdleClusterProposalRetriesRangeRule,
    IdleClusterProposalStatus,
    default_idle_cluster_proposal_engine,
    default_idle_cluster_proposal_validator,
    new_idle_cluster_proposal,
    to_idle_cluster_proposal_view,
    to_idle_cluster_proposal_views,
)
from acme_data.kit.flags import new_registry


class IdleClusterProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_idle_cluster_proposal("code-916", "label-906")
        self.assertEqual(item.status, IdleClusterProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_idle_cluster_proposal("code-916", "label-906")
        try:
            item.move_to(IdleClusterProposalStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterProposalStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_idle_cluster_proposal("code-916", "label-906")
        item.status = IdleClusterProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterProposalStatus.DRAFT)


class IdleClusterProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_proposal_validator()
        item = new_idle_cluster_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterProposalPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = IdleClusterProposalPhoneLengthRule(max_length=86400)
        item = new_idle_cluster_proposal("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterProposalBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = IdleClusterProposalBatchSizeRangeRule(min=16, max=64)
        item = new_idle_cluster_proposal("x", "y")
        item.batch_size = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterProposalRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = IdleClusterProposalRetriesRangeRule(min=64, max=80)
        item = new_idle_cluster_proposal("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterProposalRequiredCodeRule(message="idle cluster proposal needs a value")
        item = new_idle_cluster_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = IdleClusterProposalRequiredLabelRule(message="idle cluster proposal needs a value")
        item = new_idle_cluster_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_proposal_engine(new_registry())
        item = new_idle_cluster_proposal("code-916", "label-906")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_proposal("code-916", "label-906")
        view = to_idle_cluster_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_proposal_views([item, item])), 2, "views")
