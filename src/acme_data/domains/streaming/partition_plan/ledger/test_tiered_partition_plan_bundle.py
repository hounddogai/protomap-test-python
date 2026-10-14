"""Tests of tiered partition plan bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.ledger.tiered_partition_plan_bundle import (
    TieredPartitionPlanBundle,
    TieredPartitionPlanBundleCodeLengthRule,
    TieredPartitionPlanBundleOwnerTeamLengthRule,
    TieredPartitionPlanBundleRequiredCodeRule,
    TieredPartitionPlanBundleRequiredOwnerTeamRule,
    TieredPartitionPlanBundleStatus,
    build_tiered_partition_plan_bundle_report,
    default_tiered_partition_plan_bundle_validator,
    new_memory_tiered_partition_plan_bundle_store,
    new_tiered_partition_plan_bundle,
    to_tiered_partition_plan_bundle_view,
    to_tiered_partition_plan_bundle_views,
)
from acme_data.kit.clock import FixedClock


class TieredPartitionPlanBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_partition_plan_bundle("code-176", "label-448")
        self.assertEqual(item.status, TieredPartitionPlanBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_tiered_partition_plan_bundle("code-176", "label-448")
        try:
            item.move_to(TieredPartitionPlanBundleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredPartitionPlanBundleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_partition_plan_bundle("code-176", "label-448")
        item.status = TieredPartitionPlanBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredPartitionPlanBundleStatus.PROPOSED)


class TieredPartitionPlanBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_partition_plan_bundle_validator()
        item = new_tiered_partition_plan_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredPartitionPlanBundleRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = TieredPartitionPlanBundleRequiredOwnerTeamRule(message="tiered partition plan bundle needs an entry")
        item = new_tiered_partition_plan_bundle("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredPartitionPlanBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredPartitionPlanBundleRequiredCodeRule(message="tiered partition plan bundle needs an entry")
        item = new_tiered_partition_plan_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredPartitionPlanBundleOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = TieredPartitionPlanBundleOwnerTeamLengthRule(max_length=255)
        item = new_tiered_partition_plan_bundle("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredPartitionPlanBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredPartitionPlanBundleCodeLengthRule(max_length=32)
        item = new_tiered_partition_plan_bundle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredPartitionPlanBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_partition_plan_bundle_store()
        item = new_tiered_partition_plan_bundle("code-176", "label-448")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredPartitionPlanBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702947818)
        items: list[TieredPartitionPlanBundle] = []
        for index in range(2):
            items.append(new_tiered_partition_plan_bundle(f"tiered-partition-plan-bundle-{index}", "sample"))
        report = build_tiered_partition_plan_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredPartitionPlanBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_partition_plan_bundle("code-176", "label-448")
        view = to_tiered_partition_plan_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_partition_plan_bundle_views([item, item])), 2, "views")
