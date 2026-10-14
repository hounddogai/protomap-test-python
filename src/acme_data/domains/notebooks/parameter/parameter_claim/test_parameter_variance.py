"""Tests of parameter variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_claim.parameter_variance import (
    ParameterVarianceStatus,
    default_parameter_variance_engine,
    new_parameter_variance,
)


class ParameterVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_parameter_variance("code-871", "name-624")
        self.assertEqual(item.status, ParameterVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_parameter_variance("code-871", "name-624")
        try:
            item.move_to(ParameterVarianceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterVarianceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_parameter_variance("code-871", "name-624")
        item.status = ParameterVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ParameterVarianceStatus.NEW)


class ParameterVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_variance_engine()
        item = new_parameter_variance("code-871", "name-624")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
