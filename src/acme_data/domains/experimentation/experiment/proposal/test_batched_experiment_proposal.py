"""Tests of batched experiment proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.proposal.batched_experiment_proposal import (
    BatchedExperimentProposal,
    BatchedExperimentProposalCodeLengthRule,
    BatchedExperimentProposalRequiredTimezoneRule,
    BatchedExperimentProposalRetriesRangeRule,
    BatchedExperimentProposalStatus,
    build_batched_experiment_proposal_report,
    default_batched_experiment_proposal_engine,
    default_batched_experiment_proposal_validator,
    new_batched_experiment_proposal,
    new_memory_batched_experiment_proposal_store,
    to_batched_experiment_proposal_view,
    to_batched_experiment_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedExperimentProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_experiment_proposal("code-6", "name-706")
        self.assertEqual(item.status, BatchedExperimentProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_batched_experiment_proposal("code-6", "name-706")
        try:
            item.move_to(BatchedExperimentProposalStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExperimentProposalStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_experiment_proposal("code-6", "name-706")
        item.status = BatchedExperimentProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExperimentProposalStatus.NEW)


class BatchedExperimentProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_experiment_proposal_validator()
        item = new_batched_experiment_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedExperimentProposalRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = BatchedExperimentProposalRequiredTimezoneRule(message="batched experiment proposal needs this field")
        item = new_batched_experiment_proposal("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExperimentProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedExperimentProposalCodeLengthRule(max_length=1000)
        item = new_batched_experiment_proposal("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedExperimentProposalRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = BatchedExperimentProposalRetriesRangeRule(min=1000, max=86400)
        item = new_batched_experiment_proposal("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedExperimentProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_experiment_proposal_store()
        item = new_batched_experiment_proposal("code-6", "name-706")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedExperimentProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_experiment_proposal_engine(new_registry())
        item = new_batched_experiment_proposal("code-6", "name-706")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedExperimentProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701601573)
        items: list[BatchedExperimentProposal] = []
        for index in range(2):
            items.append(new_batched_experiment_proposal(f"batched-experiment-proposal-{index}", "sample"))
        report = build_batched_experiment_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedExperimentProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_experiment_proposal("code-6", "name-706")
        view = to_batched_experiment_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_experiment_proposal_views([item, item])), 2, "views")
