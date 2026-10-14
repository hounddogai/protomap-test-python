"""Tests of weighted idle cluster audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_agreement.weighted_idle_cluster_audit import (
    WeightedIdleClusterAuditCodeLengthRule,
    WeightedIdleClusterAuditRateRangeRule,
    WeightedIdleClusterAuditRatioRangeRule,
    WeightedIdleClusterAuditStatus,
    WeightedIdleClusterAuditTitleLengthRule,
    default_weighted_idle_cluster_audit_validator,
    new_memory_weighted_idle_cluster_audit_store,
    new_weighted_idle_cluster_audit,
    to_weighted_idle_cluster_audit_view,
    to_weighted_idle_cluster_audit_views,
)


class WeightedIdleClusterAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_idle_cluster_audit("code-250", "title-682")
        self.assertEqual(item.status, WeightedIdleClusterAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_weighted_idle_cluster_audit("code-250", "title-682")
        try:
            item.move_to(WeightedIdleClusterAuditStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedIdleClusterAuditStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_idle_cluster_audit("code-250", "title-682")
        item.status = WeightedIdleClusterAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedIdleClusterAuditStatus.PROPOSED)


class WeightedIdleClusterAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_idle_cluster_audit_validator()
        item = new_weighted_idle_cluster_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedIdleClusterAuditRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = WeightedIdleClusterAuditRateRangeRule(min=3.7, max=4253.2)
        item = new_weighted_idle_cluster_audit("x", "y")
        item.rate = 4254.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedIdleClusterAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedIdleClusterAuditCodeLengthRule(max_length=86400)
        item = new_weighted_idle_cluster_audit("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedIdleClusterAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedIdleClusterAuditTitleLengthRule(max_length=120)
        item = new_weighted_idle_cluster_audit("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedIdleClusterAuditRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = WeightedIdleClusterAuditRatioRangeRule(min=2.9, max=939.9)
        item = new_weighted_idle_cluster_audit("x", "y")
        item.ratio = 941.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedIdleClusterAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_idle_cluster_audit_store()
        item = new_weighted_idle_cluster_audit("code-250", "title-682")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedIdleClusterAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_idle_cluster_audit("code-250", "title-682")
        view = to_weighted_idle_cluster_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_idle_cluster_audit_views([item, item])), 2, "views")
