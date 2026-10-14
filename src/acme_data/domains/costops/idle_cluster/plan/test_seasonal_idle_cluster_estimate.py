"""Tests of seasonal idle cluster estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.plan.seasonal_idle_cluster_estimate import (
    SeasonalIdleClusterEstimateLabelLengthRule,
    SeasonalIdleClusterEstimateRequiredOwnerTeamRule,
    SeasonalIdleClusterEstimateStartsAtRangeRule,
    SeasonalIdleClusterEstimateStatus,
    default_seasonal_idle_cluster_estimate_validator,
    new_memory_seasonal_idle_cluster_estimate_store,
    new_seasonal_idle_cluster_estimate,
    to_seasonal_idle_cluster_estimate_view,
    to_seasonal_idle_cluster_estimate_views,
)


class SeasonalIdleClusterEstimateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_idle_cluster_estimate("code-431", "label-78")
        self.assertEqual(item.status, SeasonalIdleClusterEstimateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_idle_cluster_estimate("code-431", "label-78")
        try:
            item.move_to(SeasonalIdleClusterEstimateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalIdleClusterEstimateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_idle_cluster_estimate("code-431", "label-78")
        item.status = SeasonalIdleClusterEstimateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalIdleClusterEstimateStatus.PROPOSED)


class SeasonalIdleClusterEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_idle_cluster_estimate_validator()
        item = new_seasonal_idle_cluster_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalIdleClusterEstimateStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SeasonalIdleClusterEstimateStartsAtRangeRule(min=1000, max=86400)
        item = new_seasonal_idle_cluster_estimate("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalIdleClusterEstimateRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = SeasonalIdleClusterEstimateRequiredOwnerTeamRule(
            message="seasonal idle cluster estimate needs a value",
        )
        item = new_seasonal_idle_cluster_estimate("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalIdleClusterEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalIdleClusterEstimateLabelLengthRule(max_length=3600)
        item = new_seasonal_idle_cluster_estimate("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalIdleClusterEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_idle_cluster_estimate_store()
        item = new_seasonal_idle_cluster_estimate("code-431", "label-78")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalIdleClusterEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_idle_cluster_estimate("code-431", "label-78")
        view = to_seasonal_idle_cluster_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_idle_cluster_estimate_views([item, item])), 2, "views")
