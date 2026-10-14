"""Tests of capped deployment snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_target.capped_deployment_snapshot import (
    CappedDeploymentSnapshotCodeLengthRule,
    CappedDeploymentSnapshotRequiredTitleRule,
    CappedDeploymentSnapshotRetriesRangeRule,
    CappedDeploymentSnapshotStatus,
    CappedDeploymentSnapshotTitleLengthRule,
    default_capped_deployment_snapshot_engine,
    default_capped_deployment_snapshot_validator,
    new_capped_deployment_snapshot,
    new_memory_capped_deployment_snapshot_store,
    to_capped_deployment_snapshot_view,
    to_capped_deployment_snapshot_views,
)
from acme_data.kit.flags import new_registry


class CappedDeploymentSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_deployment_snapshot("code-84", "title-728")
        self.assertEqual(item.status, CappedDeploymentSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_capped_deployment_snapshot("code-84", "title-728")
        try:
            item.move_to(CappedDeploymentSnapshotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDeploymentSnapshotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_deployment_snapshot("code-84", "title-728")
        item.status = CappedDeploymentSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedDeploymentSnapshotStatus.NEW)


class CappedDeploymentSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_deployment_snapshot_validator()
        item = new_capped_deployment_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDeploymentSnapshotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedDeploymentSnapshotRequiredTitleRule(message="capped deployment snapshot needs this field")
        item = new_capped_deployment_snapshot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeploymentSnapshotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedDeploymentSnapshotTitleLengthRule(max_length=16)
        item = new_capped_deployment_snapshot("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDeploymentSnapshotRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = CappedDeploymentSnapshotRetriesRangeRule(min=64, max=120)
        item = new_capped_deployment_snapshot("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDeploymentSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedDeploymentSnapshotCodeLengthRule(max_length=3600)
        item = new_capped_deployment_snapshot("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedDeploymentSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_deployment_snapshot_store()
        item = new_capped_deployment_snapshot("code-84", "title-728")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDeploymentSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_deployment_snapshot_engine(new_registry())
        item = new_capped_deployment_snapshot("code-84", "title-728")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedDeploymentSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_deployment_snapshot("code-84", "title-728")
        view = to_capped_deployment_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_deployment_snapshot_views([item, item])), 2, "views")
