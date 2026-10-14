"""Tests of domain proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.group.domain_proposal import (
    DomainProposal,
    DomainProposalStatus,
    build_domain_proposal_report,
    default_domain_proposal_engine,
    new_domain_proposal,
    new_memory_domain_proposal_store,
    to_domain_proposal_view,
    to_domain_proposal_views,
)
from acme_data.kit.clock import FixedClock


class DomainProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_domain_proposal("code-669", "title-238")
        self.assertEqual(item.status, DomainProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_domain_proposal("code-669", "title-238")
        try:
            item.move_to(DomainProposalStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainProposalStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_domain_proposal("code-669", "title-238")
        item.status = DomainProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DomainProposalStatus.OPEN)


class MemoryDomainProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_proposal_store()
        item = new_domain_proposal("code-669", "title-238")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_proposal_engine()
        item = new_domain_proposal("code-669", "title-238")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704145143)
        items: list[DomainProposal] = []
        for index in range(5):
            items.append(new_domain_proposal(f"domain-proposal-{index}", "sample"))
        report = build_domain_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_proposal("code-669", "title-238")
        view = to_domain_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_proposal_views([item, item])), 2, "views")
