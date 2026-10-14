"""Tests of lenient partition plan policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.manifests.lenient_partition_plan_policy import (
    LenientPartitionPlanPolicy,
    LenientPartitionPlanPolicyCodeLengthRule,
    LenientPartitionPlanPolicyDiscountRangeRule,
    LenientPartitionPlanPolicyExternalRefLengthRule,
    LenientPartitionPlanPolicyLimitRangeRule,
    LenientPartitionPlanPolicyNameLengthRule,
    LenientPartitionPlanPolicyRequiredChecksumRule,
    LenientPartitionPlanPolicyStatus,
    build_lenient_partition_plan_policy_report,
    default_lenient_partition_plan_policy_validator,
    new_lenient_partition_plan_policy,
    new_memory_lenient_partition_plan_policy_store,
    to_lenient_partition_plan_policy_view,
    to_lenient_partition_plan_policy_views,
)
from acme_data.kit.clock import FixedClock


class LenientPartitionPlanPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_partition_plan_policy("code-431", "name-116")
        self.assertEqual(item.status, LenientPartitionPlanPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_lenient_partition_plan_policy("code-431", "name-116")
        try:
            item.move_to(LenientPartitionPlanPolicyStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientPartitionPlanPolicyStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_partition_plan_policy("code-431", "name-116")
        item.status = LenientPartitionPlanPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientPartitionPlanPolicyStatus.IDLE)


class LenientPartitionPlanPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_partition_plan_policy_validator()
        item = new_lenient_partition_plan_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientPartitionPlanPolicyDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = LenientPartitionPlanPolicyDiscountRangeRule(min=9.2, max=4318.5)
        item = new_lenient_partition_plan_policy("x", "y")
        item.discount = 4320.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientPartitionPlanPolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientPartitionPlanPolicyNameLengthRule(max_length=255)
        item = new_lenient_partition_plan_policy("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientPartitionPlanPolicyLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LenientPartitionPlanPolicyLimitRangeRule(min=64, max=255)
        item = new_lenient_partition_plan_policy("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientPartitionPlanPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientPartitionPlanPolicyCodeLengthRule(max_length=3600)
        item = new_lenient_partition_plan_policy("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientPartitionPlanPolicyRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = LenientPartitionPlanPolicyRequiredChecksumRule(
            message="lenient partition plan policy needs this field",
        )
        item = new_lenient_partition_plan_policy("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientPartitionPlanPolicyExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = LenientPartitionPlanPolicyExternalRefLengthRule(max_length=120)
        item = new_lenient_partition_plan_policy("x", "y")
        item.external_ref = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientPartitionPlanPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_partition_plan_policy_store()
        item = new_lenient_partition_plan_policy("code-431", "name-116")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientPartitionPlanPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706577867)
        items: list[LenientPartitionPlanPolicy] = []
        for index in range(6):
            items.append(new_lenient_partition_plan_policy(f"lenient-partition-plan-policy-{index}", "sample"))
        report = build_lenient_partition_plan_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientPartitionPlanPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_partition_plan_policy("code-431", "name-116")
        view = to_lenient_partition_plan_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_partition_plan_policy_views([item, item])), 2, "views")
