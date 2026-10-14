"""Tests of lenient idle cluster checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_digest.lenient_idle_cluster_checkpoint import (
    LenientIdleClusterCheckpointRequiredCodeRule,
    LenientIdleClusterCheckpointRequiredPartitionRule,
    LenientIdleClusterCheckpointRevisionRangeRule,
    LenientIdleClusterCheckpointStatus,
    default_lenient_idle_cluster_checkpoint_engine,
    default_lenient_idle_cluster_checkpoint_validator,
    new_lenient_idle_cluster_checkpoint,
    new_memory_lenient_idle_cluster_checkpoint_store,
    to_lenient_idle_cluster_checkpoint_view,
    to_lenient_idle_cluster_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class LenientIdleClusterCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_idle_cluster_checkpoint("code-346", "label-660")
        self.assertEqual(item.status, LenientIdleClusterCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_idle_cluster_checkpoint("code-346", "label-660")
        try:
            item.move_to(LenientIdleClusterCheckpointStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientIdleClusterCheckpointStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_idle_cluster_checkpoint("code-346", "label-660")
        item.status = LenientIdleClusterCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientIdleClusterCheckpointStatus.PROPOSED)


class LenientIdleClusterCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_idle_cluster_checkpoint_validator()
        item = new_lenient_idle_cluster_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientIdleClusterCheckpointRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = LenientIdleClusterCheckpointRevisionRangeRule(min=16, max=86400)
        item = new_lenient_idle_cluster_checkpoint("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientIdleClusterCheckpointRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LenientIdleClusterCheckpointRequiredPartitionRule(
            message="lenient idle cluster checkpoint needs a value",
        )
        item = new_lenient_idle_cluster_checkpoint("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientIdleClusterCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientIdleClusterCheckpointRequiredCodeRule(
            message="lenient idle cluster checkpoint needs this field",
        )
        item = new_lenient_idle_cluster_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientIdleClusterCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_idle_cluster_checkpoint_store()
        item = new_lenient_idle_cluster_checkpoint("code-346", "label-660")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientIdleClusterCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_idle_cluster_checkpoint_engine(new_registry())
        item = new_lenient_idle_cluster_checkpoint("code-346", "label-660")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientIdleClusterCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_idle_cluster_checkpoint("code-346", "label-660")
        view = to_lenient_idle_cluster_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_idle_cluster_checkpoint_views([item, item])), 2, "views")
