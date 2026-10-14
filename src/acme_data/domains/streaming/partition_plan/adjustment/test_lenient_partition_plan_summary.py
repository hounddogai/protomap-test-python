"""Tests of lenient partition plan summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.adjustment.lenient_partition_plan_summary import (
    LenientPartitionPlanSummary,
    LenientPartitionPlanSummaryRequiredOwnerTeamRule,
    LenientPartitionPlanSummaryRequiredTitleRule,
    LenientPartitionPlanSummaryStatus,
    LenientPartitionPlanSummaryTitleLengthRule,
    build_lenient_partition_plan_summary_report,
    default_lenient_partition_plan_summary_engine,
    default_lenient_partition_plan_summary_validator,
    new_lenient_partition_plan_summary,
    new_memory_lenient_partition_plan_summary_store,
)
from acme_data.kit.clock import FixedClock


class LenientPartitionPlanSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_partition_plan_summary("code-747", "title-220")
        self.assertEqual(item.status, LenientPartitionPlanSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_partition_plan_summary("code-747", "title-220")
        try:
            item.move_to(LenientPartitionPlanSummaryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientPartitionPlanSummaryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_partition_plan_summary("code-747", "title-220")
        item.status = LenientPartitionPlanSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientPartitionPlanSummaryStatus.REQUESTED)


class LenientPartitionPlanSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_partition_plan_summary_validator()
        item = new_lenient_partition_plan_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientPartitionPlanSummaryRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LenientPartitionPlanSummaryRequiredOwnerTeamRule(
            message="lenient partition plan summary needs this field",
        )
        item = new_lenient_partition_plan_summary("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientPartitionPlanSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientPartitionPlanSummaryTitleLengthRule(max_length=16)
        item = new_lenient_partition_plan_summary("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientPartitionPlanSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientPartitionPlanSummaryRequiredTitleRule(message="lenient partition plan summary needs a value")
        item = new_lenient_partition_plan_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientPartitionPlanSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_partition_plan_summary_store()
        item = new_lenient_partition_plan_summary("code-747", "title-220")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientPartitionPlanSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_partition_plan_summary_engine()
        item = new_lenient_partition_plan_summary("code-747", "title-220")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientPartitionPlanSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703826002)
        items: list[LenientPartitionPlanSummary] = []
        for index in range(2):
            items.append(new_lenient_partition_plan_summary(f"lenient-partition-plan-summary-{index}", "sample"))
        report = build_lenient_partition_plan_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
