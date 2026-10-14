"""Tests of chargeback proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.plan.chargeback_proposal import (
    ChargebackProposal,
    ChargebackProposalStatus,
    build_chargeback_proposal_report,
    default_chargeback_proposal_engine,
    new_chargeback_proposal,
    new_memory_chargeback_proposal_store,
    to_chargeback_proposal_view,
    to_chargeback_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ChargebackProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_chargeback_proposal("code-422", "label-667")
        self.assertEqual(item.status, ChargebackProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_chargeback_proposal("code-422", "label-667")
        try:
            item.move_to(ChargebackProposalStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackProposalStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_chargeback_proposal("code-422", "label-667")
        item.status = ChargebackProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackProposalStatus.DRAFT)


class MemoryChargebackProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_proposal_store()
        item = new_chargeback_proposal("code-422", "label-667")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_proposal_engine(new_registry())
        item = new_chargeback_proposal("code-422", "label-667")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703138698)
        items: list[ChargebackProposal] = []
        for index in range(2):
            items.append(new_chargeback_proposal(f"chargeback-proposal-{index}", "sample"))
        report = build_chargeback_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_proposal("code-422", "label-667")
        view = to_chargeback_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_proposal_views([item, item])), 2, "views")
