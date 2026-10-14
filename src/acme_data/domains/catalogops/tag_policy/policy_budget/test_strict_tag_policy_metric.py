"""Tests of strict tag policy metric."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_budget.strict_tag_policy_metric import (
    StrictTagPolicyMetricStatus,
    default_strict_tag_policy_metric_engine,
    new_memory_strict_tag_policy_metric_store,
    new_strict_tag_policy_metric,
    to_strict_tag_policy_metric_view,
    to_strict_tag_policy_metric_views,
)
from acme_data.kit.flags import new_registry


class StrictTagPolicyMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_tag_policy_metric("code-112", "name-69")
        self.assertEqual(item.status, StrictTagPolicyMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_tag_policy_metric("code-112", "name-69")
        try:
            item.move_to(StrictTagPolicyMetricStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictTagPolicyMetricStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_tag_policy_metric("code-112", "name-69")
        item.status = StrictTagPolicyMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictTagPolicyMetricStatus.NEW)


class MemoryStrictTagPolicyMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_tag_policy_metric_store()
        item = new_strict_tag_policy_metric("code-112", "name-69")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictTagPolicyMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_tag_policy_metric_engine(new_registry())
        item = new_strict_tag_policy_metric("code-112", "name-69")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictTagPolicyMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_tag_policy_metric("code-112", "name-69")
        view = to_strict_tag_policy_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_tag_policy_metric_views([item, item])), 2, "views")
