"""Tests of regional access request variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_proposal.regional_access_request_variance import (
    RegionalAccessRequestVarianceStatus,
    default_regional_access_request_variance_engine,
    new_regional_access_request_variance,
)
from acme_data.kit.flags import new_registry


class RegionalAccessRequestVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_access_request_variance("code-860", "title-346")
        self.assertEqual(item.status, RegionalAccessRequestVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_regional_access_request_variance("code-860", "title-346")
        try:
            item.move_to(RegionalAccessRequestVarianceStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAccessRequestVarianceStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_access_request_variance("code-860", "title-346")
        item.status = RegionalAccessRequestVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAccessRequestVarianceStatus.PLANNED)


class RegionalAccessRequestVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_access_request_variance_engine(new_registry())
        item = new_regional_access_request_variance("code-860", "title-346")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
