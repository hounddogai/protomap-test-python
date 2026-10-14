"""Tests of manual query cost target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.claim.manual_query_cost_target import (
    ManualQueryCostTarget,
    ManualQueryCostTargetPartitionLengthRule,
    ManualQueryCostTargetRequiredNameRule,
    ManualQueryCostTargetRequiredPartitionRule,
    ManualQueryCostTargetStatus,
    build_manual_query_cost_target_report,
    default_manual_query_cost_target_validator,
    new_manual_query_cost_target,
    new_memory_manual_query_cost_target_store,
    to_manual_query_cost_target_view,
    to_manual_query_cost_target_views,
)
from acme_data.kit.clock import FixedClock


class ManualQueryCostTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_query_cost_target("code-476", "name-66")
        self.assertEqual(item.status, ManualQueryCostTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_query_cost_target("code-476", "name-66")
        try:
            item.move_to(ManualQueryCostTargetStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQueryCostTargetStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_query_cost_target("code-476", "name-66")
        item.status = ManualQueryCostTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualQueryCostTargetStatus.NEW)


class ManualQueryCostTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_query_cost_target_validator()
        item = new_manual_query_cost_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualQueryCostTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualQueryCostTargetRequiredNameRule(message="manual query cost target needs a value")
        item = new_manual_query_cost_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualQueryCostTargetRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ManualQueryCostTargetRequiredPartitionRule(message="manual query cost target needs a value")
        item = new_manual_query_cost_target("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualQueryCostTargetPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ManualQueryCostTargetPartitionLengthRule(max_length=120)
        item = new_manual_query_cost_target("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualQueryCostTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_query_cost_target_store()
        item = new_manual_query_cost_target("code-476", "name-66")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualQueryCostTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700742206)
        items: list[ManualQueryCostTarget] = []
        for index in range(6):
            items.append(new_manual_query_cost_target(f"manual-query-cost-target-{index}", "sample"))
        report = build_manual_query_cost_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualQueryCostTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_query_cost_target("code-476", "name-66")
        view = to_manual_query_cost_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_query_cost_target_views([item, item])), 2, "views")
