"""Tests of rolling classification proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.override_item.rolling_classification_proposal import (
    RollingClassificationProposalStatus,
    default_rolling_classification_proposal_engine,
    new_memory_rolling_classification_proposal_store,
    new_rolling_classification_proposal,
    to_rolling_classification_proposal_view,
    to_rolling_classification_proposal_views,
)
from acme_data.kit.flags import new_registry


class RollingClassificationProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_classification_proposal("code-26", "title-886")
        self.assertEqual(item.status, RollingClassificationProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_rolling_classification_proposal("code-26", "title-886")
        try:
            item.move_to(RollingClassificationProposalStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingClassificationProposalStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_classification_proposal("code-26", "title-886")
        item.status = RollingClassificationProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingClassificationProposalStatus.OPEN)


class MemoryRollingClassificationProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_classification_proposal_store()
        item = new_rolling_classification_proposal("code-26", "title-886")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingClassificationProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_classification_proposal_engine(new_registry())
        item = new_rolling_classification_proposal("code-26", "title-886")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingClassificationProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_classification_proposal("code-26", "title-886")
        view = to_rolling_classification_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_classification_proposal_views([item, item])), 2, "views")
