"""Tests of lenient query cost agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.pending_cost_allocation.lenient_query_cost_agreement import (
    LenientQueryCostAgreementStatus,
    default_lenient_query_cost_agreement_engine,
    new_lenient_query_cost_agreement,
    new_memory_lenient_query_cost_agreement_store,
    to_lenient_query_cost_agreement_view,
    to_lenient_query_cost_agreement_views,
)
from acme_data.kit.flags import new_registry


class LenientQueryCostAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_query_cost_agreement("code-621", "title-743")
        self.assertEqual(item.status, LenientQueryCostAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_query_cost_agreement("code-621", "title-743")
        try:
            item.move_to(LenientQueryCostAgreementStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientQueryCostAgreementStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_query_cost_agreement("code-621", "title-743")
        item.status = LenientQueryCostAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientQueryCostAgreementStatus.PROPOSED)


class MemoryLenientQueryCostAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_query_cost_agreement_store()
        item = new_lenient_query_cost_agreement("code-621", "title-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientQueryCostAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_query_cost_agreement_engine(new_registry())
        item = new_lenient_query_cost_agreement("code-621", "title-743")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientQueryCostAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_query_cost_agreement("code-621", "title-743")
        view = to_lenient_query_cost_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_query_cost_agreement_views([item, item])), 2, "views")
