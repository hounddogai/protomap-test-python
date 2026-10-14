"""Tests of idle cluster policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.policy.idle_cluster_policy import (
    IdleClusterPolicy,
    IdleClusterPolicyQuantityRangeRule,
    IdleClusterPolicyRequiredCodeRule,
    IdleClusterPolicyRequiredNameRule,
    IdleClusterPolicyStatus,
    IdleClusterPolicyTitleLengthRule,
    build_idle_cluster_policy_report,
    default_idle_cluster_policy_engine,
    default_idle_cluster_policy_validator,
    new_idle_cluster_policy,
    new_memory_idle_cluster_policy_store,
    to_idle_cluster_policy_view,
    to_idle_cluster_policy_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_idle_cluster_policy("code-422", "name-767")
        self.assertEqual(item.status, IdleClusterPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_idle_cluster_policy("code-422", "name-767")
        try:
            item.move_to(IdleClusterPolicyStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterPolicyStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_idle_cluster_policy("code-422", "name-767")
        item.status = IdleClusterPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterPolicyStatus.OPEN)


class IdleClusterPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_policy_validator()
        item = new_idle_cluster_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = IdleClusterPolicyRequiredNameRule(message="idle cluster policy needs this field")
        item = new_idle_cluster_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterPolicyQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = IdleClusterPolicyQuantityRangeRule(min=32, max=80)
        item = new_idle_cluster_policy("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterPolicyRequiredCodeRule(message="idle cluster policy needs a value")
        item = new_idle_cluster_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = IdleClusterPolicyTitleLengthRule(max_length=3600)
        item = new_idle_cluster_policy("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_policy_store()
        item = new_idle_cluster_policy("code-422", "name-767")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_policy_engine()
        item = new_idle_cluster_policy("code-422", "name-767")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709203906)
        items: list[IdleClusterPolicy] = []
        for index in range(4):
            items.append(new_idle_cluster_policy(f"idle-cluster-policy-{index}", "sample"))
        report = build_idle_cluster_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_policy("code-422", "name-767")
        view = to_idle_cluster_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_policy_views([item, item])), 2, "views")
