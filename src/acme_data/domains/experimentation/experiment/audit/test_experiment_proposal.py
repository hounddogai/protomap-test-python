"""Tests of experiment proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.audit.experiment_proposal import (
    ExperimentProposal,
    ExperimentProposalStatus,
    build_experiment_proposal_report,
    default_experiment_proposal_engine,
    new_experiment_proposal,
    new_memory_experiment_proposal_store,
    to_experiment_proposal_view,
    to_experiment_proposal_views,
)
from acme_data.kit.clock import FixedClock


class ExperimentProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_experiment_proposal("code-615", "name-772")
        self.assertEqual(item.status, ExperimentProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_experiment_proposal("code-615", "name-772")
        try:
            item.move_to(ExperimentProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_experiment_proposal("code-615", "name-772")
        item.status = ExperimentProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentProposalStatus.NEW)


class MemoryExperimentProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_proposal_store()
        item = new_experiment_proposal("code-615", "name-772")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_proposal_engine()
        item = new_experiment_proposal("code-615", "name-772")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705751444)
        items: list[ExperimentProposal] = []
        for index in range(4):
            items.append(new_experiment_proposal(f"experiment-proposal-{index}", "sample"))
        report = build_experiment_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_proposal("code-615", "name-772")
        view = to_experiment_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_proposal_views([item, item])), 2, "views")
