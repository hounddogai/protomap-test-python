"""Tests of purpose rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.metric.purpose_rollup import (
    PurposeRollupStatus,
    default_purpose_rollup_engine,
    new_purpose_rollup,
)
from acme_data.kit.flags import new_registry


class PurposeRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_purpose_rollup("code-937", "title-478")
        self.assertEqual(item.status, PurposeRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_purpose_rollup("code-937", "title-478")
        try:
            item.move_to(PurposeRollupStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeRollupStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_purpose_rollup("code-937", "title-478")
        item.status = PurposeRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PurposeRollupStatus.CREATED)


class PurposeRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_rollup_engine(new_registry())
        item = new_purpose_rollup("code-937", "title-478")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
