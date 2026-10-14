"""Tests of global shadow claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_record.global_shadow_claim import (
    GlobalShadowClaimStatus,
    default_global_shadow_claim_engine,
    new_global_shadow_claim,
)
from acme_data.kit.flags import new_registry


class GlobalShadowClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_shadow_claim("code-195", "name-888")
        self.assertEqual(item.status, GlobalShadowClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_global_shadow_claim("code-195", "name-888")
        try:
            item.move_to(GlobalShadowClaimStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalShadowClaimStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_shadow_claim("code-195", "name-888")
        item.status = GlobalShadowClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalShadowClaimStatus.PLANNED)


class GlobalShadowClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_shadow_claim_engine(new_registry())
        item = new_global_shadow_claim("code-195", "name-888")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
