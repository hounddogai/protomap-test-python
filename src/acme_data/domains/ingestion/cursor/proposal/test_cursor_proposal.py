"""Tests of cursor proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.proposal.cursor_proposal import (
    CursorProposalStatus,
    default_cursor_proposal_engine,
    new_cursor_proposal,
    to_cursor_proposal_view,
    to_cursor_proposal_views,
)
from acme_data.kit.flags import new_registry


class CursorProposalTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_proposal("code-663", "label-69")
        self.assertEqual(item.status, CursorProposalStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_cursor_proposal("code-663", "label-69")
        try:
            item.move_to(CursorProposalStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorProposalStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_proposal("code-663", "label-69")
        item.status = CursorProposalStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorProposalStatus.CREATED)


class CursorProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_proposal_engine(new_registry())
        item = new_cursor_proposal("code-663", "label-69")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_proposal("code-663", "label-69")
        view = to_cursor_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_proposal_views([item, item])), 2, "views")
