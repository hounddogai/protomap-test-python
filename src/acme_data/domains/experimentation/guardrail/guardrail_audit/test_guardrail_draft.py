"""Tests of guardrail draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_audit.guardrail_draft import (
    GuardrailDraftStatus,
    default_guardrail_draft_engine,
    new_guardrail_draft,
)
from acme_data.kit.flags import new_registry


class GuardrailDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_guardrail_draft("code-16", "title-338")
        self.assertEqual(item.status, GuardrailDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_guardrail_draft("code-16", "title-338")
        try:
            item.move_to(GuardrailDraftStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailDraftStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_guardrail_draft("code-16", "title-338")
        item.status = GuardrailDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GuardrailDraftStatus.PROPOSED)


class GuardrailDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_draft_engine(new_registry())
        item = new_guardrail_draft("code-16", "title-338")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
