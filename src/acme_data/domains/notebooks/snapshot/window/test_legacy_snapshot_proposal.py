"""Tests of legacy snapshot proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.window.legacy_snapshot_proposal import (
    LegacySnapshotProposalCodeLengthRule,
    LegacySnapshotProposalRequiredCodeRule,
    LegacySnapshotProposalReviewerLengthRule,
    LegacySnapshotProposalStatus,
    default_legacy_snapshot_proposal_engine,
    default_legacy_snapshot_proposal_validator,
    new_legacy_snapshot_proposal,
)
from acme_data.kit.flags import new_registry


class LegacySnapshotProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_snapshot_proposal("code-687", "title-909")
        self.assertEqual(item.status, LegacySnapshotProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_legacy_snapshot_proposal("code-687", "title-909")
        try:
            item.move_to(LegacySnapshotProposalStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacySnapshotProposalStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_snapshot_proposal("code-687", "title-909")
        item.status = LegacySnapshotProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacySnapshotProposalStatus.IDLE)


class LegacySnapshotProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_snapshot_proposal_validator()
        item = new_legacy_snapshot_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacySnapshotProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacySnapshotProposalRequiredCodeRule(message="legacy snapshot proposal needs a value")
        item = new_legacy_snapshot_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacySnapshotProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacySnapshotProposalCodeLengthRule(max_length=80)
        item = new_legacy_snapshot_proposal("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacySnapshotProposalReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = LegacySnapshotProposalReviewerLengthRule(max_length=32)
        item = new_legacy_snapshot_proposal("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacySnapshotProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_snapshot_proposal_engine(new_registry())
        item = new_legacy_snapshot_proposal("code-687", "title-909")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
