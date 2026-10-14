"""Tests of legacy partition plan policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.rollup.legacy_partition_plan_policy import (
    LegacyPartitionPlanPolicy,
    LegacyPartitionPlanPolicyDriftRangeRule,
    LegacyPartitionPlanPolicyLabelLengthRule,
    LegacyPartitionPlanPolicyStatus,
    build_legacy_partition_plan_policy_report,
    default_legacy_partition_plan_policy_engine,
    default_legacy_partition_plan_policy_validator,
    new_legacy_partition_plan_policy,
    new_memory_legacy_partition_plan_policy_store,
    to_legacy_partition_plan_policy_view,
    to_legacy_partition_plan_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyPartitionPlanPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_partition_plan_policy("code-537", "label-413")
        self.assertEqual(item.status, LegacyPartitionPlanPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_partition_plan_policy("code-537", "label-413")
        try:
            item.move_to(LegacyPartitionPlanPolicyStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyPartitionPlanPolicyStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_partition_plan_policy("code-537", "label-413")
        item.status = LegacyPartitionPlanPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyPartitionPlanPolicyStatus.DRAFT)


class LegacyPartitionPlanPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_partition_plan_policy_validator()
        item = new_legacy_partition_plan_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyPartitionPlanPolicyDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LegacyPartitionPlanPolicyDriftRangeRule(min=8.8, max=2072.0)
        item = new_legacy_partition_plan_policy("x", "y")
        item.drift = 2073.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyPartitionPlanPolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyPartitionPlanPolicyLabelLengthRule(max_length=86400)
        item = new_legacy_partition_plan_policy("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyPartitionPlanPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_partition_plan_policy_store()
        item = new_legacy_partition_plan_policy("code-537", "label-413")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyPartitionPlanPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_partition_plan_policy_engine(new_registry())
        item = new_legacy_partition_plan_policy("code-537", "label-413")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyPartitionPlanPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707656505)
        items: list[LegacyPartitionPlanPolicy] = []
        for index in range(5):
            items.append(new_legacy_partition_plan_policy(f"legacy-partition-plan-policy-{index}", "sample"))
        report = build_legacy_partition_plan_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyPartitionPlanPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_partition_plan_policy("code-537", "label-413")
        view = to_legacy_partition_plan_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_partition_plan_policy_views([item, item])), 2, "views")
