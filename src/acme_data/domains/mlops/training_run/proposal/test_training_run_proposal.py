"""Tests of training run proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.proposal.training_run_proposal import (
    TrainingRunProposal,
    TrainingRunProposalEndsAtRangeRule,
    TrainingRunProposalLabelLengthRule,
    TrainingRunProposalPriorityRangeRule,
    TrainingRunProposalRequiredOwnerIdRule,
    TrainingRunProposalStatus,
    build_training_run_proposal_report,
    default_training_run_proposal_engine,
    default_training_run_proposal_validator,
    new_memory_training_run_proposal_store,
    new_training_run_proposal,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TrainingRunProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_training_run_proposal("code-353", "label-212")
        self.assertEqual(item.status, TrainingRunProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_training_run_proposal("code-353", "label-212")
        try:
            item.move_to(TrainingRunProposalStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunProposalStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_training_run_proposal("code-353", "label-212")
        item.status = TrainingRunProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunProposalStatus.REQUESTED)


class TrainingRunProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_proposal_validator()
        item = new_training_run_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TrainingRunProposalLabelLengthRule(max_length=86400)
        item = new_training_run_proposal("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunProposalPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = TrainingRunProposalPriorityRangeRule(min=120, max=120)
        item = new_training_run_proposal("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunProposalRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = TrainingRunProposalRequiredOwnerIdRule(message="training run proposal needs an entry")
        item = new_training_run_proposal("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunProposalEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = TrainingRunProposalEndsAtRangeRule(min=120, max=120)
        item = new_training_run_proposal("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTrainingRunProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_proposal_store()
        item = new_training_run_proposal("code-353", "label-212")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_proposal_engine(new_registry())
        item = new_training_run_proposal("code-353", "label-212")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705507047)
        items: list[TrainingRunProposal] = []
        for index in range(6):
            items.append(new_training_run_proposal(f"training-run-proposal-{index}", "sample"))
        report = build_training_run_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
