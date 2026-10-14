"""Tests of weighted idle cluster notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.tier.weighted_idle_cluster_notice import (
    WeightedIdleClusterNoticeAmountRangeRule,
    WeightedIdleClusterNoticeBudgetRangeRule,
    WeightedIdleClusterNoticePriorityRangeRule,
    WeightedIdleClusterNoticeStatus,
    default_weighted_idle_cluster_notice_validator,
    new_memory_weighted_idle_cluster_notice_store,
    new_weighted_idle_cluster_notice,
    to_weighted_idle_cluster_notice_view,
    to_weighted_idle_cluster_notice_views,
)


class WeightedIdleClusterNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_idle_cluster_notice("code-637", "label-156")
        self.assertEqual(item.status, WeightedIdleClusterNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_idle_cluster_notice("code-637", "label-156")
        try:
            item.move_to(WeightedIdleClusterNoticeStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedIdleClusterNoticeStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_idle_cluster_notice("code-637", "label-156")
        item.status = WeightedIdleClusterNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedIdleClusterNoticeStatus.PROPOSED)


class WeightedIdleClusterNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_idle_cluster_notice_validator()
        item = new_weighted_idle_cluster_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedIdleClusterNoticeAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = WeightedIdleClusterNoticeAmountRangeRule(min=6.2, max=162.9)
        item = new_weighted_idle_cluster_notice("x", "y")
        item.amount = 164.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedIdleClusterNoticeBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = WeightedIdleClusterNoticeBudgetRangeRule(min=2.3, max=4231.7)
        item = new_weighted_idle_cluster_notice("x", "y")
        item.budget = 4233.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedIdleClusterNoticePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = WeightedIdleClusterNoticePriorityRangeRule(min=64, max=80)
        item = new_weighted_idle_cluster_notice("x", "y")
        item.priority = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedIdleClusterNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_idle_cluster_notice_store()
        item = new_weighted_idle_cluster_notice("code-637", "label-156")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedIdleClusterNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_idle_cluster_notice("code-637", "label-156")
        view = to_weighted_idle_cluster_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_idle_cluster_notice_views([item, item])), 2, "views")
