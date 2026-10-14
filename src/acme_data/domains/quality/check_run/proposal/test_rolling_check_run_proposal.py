"""Tests of rolling check run proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.proposal.rolling_check_run_proposal import (
    RollingCheckRunProposalStatus,
    default_rolling_check_run_proposal_engine,
    new_memory_rolling_check_run_proposal_store,
    new_rolling_check_run_proposal,
)
from acme_data.kit.flags import new_registry


class RollingCheckRunProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_check_run_proposal("code-885", "name-16")
        self.assertEqual(item.status, RollingCheckRunProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_check_run_proposal("code-885", "name-16")
        try:
            item.move_to(RollingCheckRunProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCheckRunProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_check_run_proposal("code-885", "name-16")
        item.status = RollingCheckRunProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingCheckRunProposalStatus.PROPOSED)


class MemoryRollingCheckRunProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_check_run_proposal_store()
        item = new_rolling_check_run_proposal("code-885", "name-16")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingCheckRunProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_check_run_proposal_engine(new_registry())
        item = new_rolling_check_run_proposal("code-885", "name-16")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
