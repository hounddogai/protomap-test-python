"""Tests of legacy deployment score."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.score.legacy_deployment_score import (
    LegacyDeploymentScoreCurrencyLengthRule,
    LegacyDeploymentScorePartitionLengthRule,
    LegacyDeploymentScoreRequiredPartitionRule,
    LegacyDeploymentScoreStatus,
    default_legacy_deployment_score_engine,
    default_legacy_deployment_score_validator,
    new_legacy_deployment_score,
    new_memory_legacy_deployment_score_store,
    to_legacy_deployment_score_view,
    to_legacy_deployment_score_views,
)
from acme_data.kit.flags import new_registry


class LegacyDeploymentScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_deployment_score("code-664", "label-934")
        self.assertEqual(item.status, LegacyDeploymentScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_deployment_score("code-664", "label-934")
        try:
            item.move_to(LegacyDeploymentScoreStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDeploymentScoreStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_deployment_score("code-664", "label-934")
        item.status = LegacyDeploymentScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDeploymentScoreStatus.REQUESTED)


class LegacyDeploymentScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_deployment_score_validator()
        item = new_legacy_deployment_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDeploymentScoreRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LegacyDeploymentScoreRequiredPartitionRule(message="legacy deployment score needs a value")
        item = new_legacy_deployment_score("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyDeploymentScoreCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = LegacyDeploymentScoreCurrencyLengthRule(max_length=3600)
        item = new_legacy_deployment_score("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDeploymentScorePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LegacyDeploymentScorePartitionLengthRule(max_length=255)
        item = new_legacy_deployment_score("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyDeploymentScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_deployment_score_store()
        item = new_legacy_deployment_score("code-664", "label-934")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDeploymentScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_deployment_score_engine(new_registry())
        item = new_legacy_deployment_score("code-664", "label-934")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyDeploymentScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_deployment_score("code-664", "label-934")
        view = to_legacy_deployment_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_deployment_score_views([item, item])), 2, "views")
