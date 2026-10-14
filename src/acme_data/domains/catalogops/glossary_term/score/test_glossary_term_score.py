"""Tests of glossary term score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.score.glossary_term_score import (
    GlossaryTermScoreStatus,
    default_glossary_term_score_engine,
    new_glossary_term_score,
)
from acme_data.kit.flags import new_registry


class GlossaryTermScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_glossary_term_score("code-456", "title-359")
        self.assertEqual(item.status, GlossaryTermScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_glossary_term_score("code-456", "title-359")
        try:
            item.move_to(GlossaryTermScoreStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermScoreStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_glossary_term_score("code-456", "title-359")
        item.status = GlossaryTermScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermScoreStatus.DRAFT)


class GlossaryTermScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_score_engine(new_registry())
        item = new_glossary_term_score("code-456", "title-359")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
