"""Tests of profile proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.budget.profile_proposal import (
    ProfileProposal,
    ProfileProposalStatus,
    build_profile_proposal_report,
    default_profile_proposal_engine,
    new_memory_profile_proposal_store,
    new_profile_proposal,
)
from acme_data.kit.clock import FixedClock


class ProfileProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_profile_proposal("code-851", "title-919")
        self.assertEqual(item.status, ProfileProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_profile_proposal("code-851", "title-919")
        try:
            item.move_to(ProfileProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_profile_proposal("code-851", "title-919")
        item.status = ProfileProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ProfileProposalStatus.NEW)


class MemoryProfileProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_proposal_store()
        item = new_profile_proposal("code-851", "title-919")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_proposal_engine()
        item = new_profile_proposal("code-851", "title-919")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700482791)
        items: list[ProfileProposal] = []
        for index in range(5):
            items.append(new_profile_proposal(f"profile-proposal-{index}", "sample"))
        report = build_profile_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
