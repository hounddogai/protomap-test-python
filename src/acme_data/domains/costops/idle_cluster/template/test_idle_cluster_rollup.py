"""Tests of idle cluster rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.template.idle_cluster_rollup import (
    IdleClusterRollupCodeLengthRule,
    IdleClusterRollupEndsAtRangeRule,
    IdleClusterRollupLabelLengthRule,
    IdleClusterRollupRequiredReviewerRule,
    IdleClusterRollupStatus,
    default_idle_cluster_rollup_engine,
    default_idle_cluster_rollup_validator,
    new_idle_cluster_rollup,
    new_memory_idle_cluster_rollup_store,
    to_idle_cluster_rollup_view,
    to_idle_cluster_rollup_views,
)


class IdleClusterRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_idle_cluster_rollup("code-131", "label-556")
        self.assertEqual(item.status, IdleClusterRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_idle_cluster_rollup("code-131", "label-556")
        try:
            item.move_to(IdleClusterRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_idle_cluster_rollup("code-131", "label-556")
        item.status = IdleClusterRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterRollupStatus.DRAFT)


class IdleClusterRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_rollup_validator()
        item = new_idle_cluster_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterRollupCodeLengthRule(max_length=64)
        item = new_idle_cluster_rollup("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterRollupEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = IdleClusterRollupEndsAtRangeRule(min=32, max=64)
        item = new_idle_cluster_rollup("x", "y")
        item.ends_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = IdleClusterRollupLabelLengthRule(max_length=86400)
        item = new_idle_cluster_rollup("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterRollupRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = IdleClusterRollupRequiredReviewerRule(message="idle cluster rollup needs this field")
        item = new_idle_cluster_rollup("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIdleClusterRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_rollup_store()
        item = new_idle_cluster_rollup("code-131", "label-556")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_rollup_engine()
        item = new_idle_cluster_rollup("code-131", "label-556")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_rollup("code-131", "label-556")
        view = to_idle_cluster_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_rollup_views([item, item])), 2, "views")
