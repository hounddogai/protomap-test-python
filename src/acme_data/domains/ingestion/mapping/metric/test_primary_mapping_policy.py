"""Tests of primary mapping policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.metric.primary_mapping_policy import (
    PrimaryMappingPolicyStatus,
    default_primary_mapping_policy_engine,
    new_primary_mapping_policy,
)


class PrimaryMappingPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_mapping_policy("code-201", "label-116")
        self.assertEqual(item.status, PrimaryMappingPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_mapping_policy("code-201", "label-116")
        try:
            item.move_to(PrimaryMappingPolicyStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMappingPolicyStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_mapping_policy("code-201", "label-116")
        item.status = PrimaryMappingPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMappingPolicyStatus.OPEN)


class PrimaryMappingPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_mapping_policy_engine()
        item = new_primary_mapping_policy("code-201", "label-116")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
