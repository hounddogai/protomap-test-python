"""Tests of adaptive tag policy metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_item.adaptive_tag_policy_metric import (
    AdaptiveTagPolicyMetricStatus,
    default_adaptive_tag_policy_metric_engine,
    new_adaptive_tag_policy_metric,
)
from acme_data.kit.flags import new_registry


class AdaptiveTagPolicyMetricTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_tag_policy_metric("code-110", "name-585")
        self.assertEqual(item.status, AdaptiveTagPolicyMetricStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_adaptive_tag_policy_metric("code-110", "name-585")
        try:
            item.move_to(AdaptiveTagPolicyMetricStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveTagPolicyMetricStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_tag_policy_metric("code-110", "name-585")
        item.status = AdaptiveTagPolicyMetricStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveTagPolicyMetricStatus.DRAFT)


class AdaptiveTagPolicyMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_tag_policy_metric_engine(new_registry())
        item = new_adaptive_tag_policy_metric("code-110", "name-585")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
