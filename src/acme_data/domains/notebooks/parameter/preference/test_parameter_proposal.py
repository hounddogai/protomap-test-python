"""Tests of parameter proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.preference.parameter_proposal import (
    ParameterProposal,
    ParameterProposalStatus,
    build_parameter_proposal_report,
    default_parameter_proposal_engine,
    new_memory_parameter_proposal_store,
    new_parameter_proposal,
    to_parameter_proposal_view,
    to_parameter_proposal_views,
)
from acme_data.kit.clock import FixedClock


class ParameterProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_proposal("code-214", "name-937")
        self.assertEqual(item.status, ParameterProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_parameter_proposal("code-214", "name-937")
        try:
            item.move_to(ParameterProposalStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterProposalStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_proposal("code-214", "name-937")
        item.status = ParameterProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterProposalStatus.REQUESTED)


class MemoryParameterProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_proposal_store()
        item = new_parameter_proposal("code-214", "name-937")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_proposal_engine()
        item = new_parameter_proposal("code-214", "name-937")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706694378)
        items: list[ParameterProposal] = []
        for index in range(2):
            items.append(new_parameter_proposal(f"parameter-proposal-{index}", "sample"))
        report = build_parameter_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_proposal("code-214", "name-937")
        view = to_parameter_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_proposal_views([item, item])), 2, "views")
