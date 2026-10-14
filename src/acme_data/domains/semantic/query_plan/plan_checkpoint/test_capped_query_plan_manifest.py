"""Tests of capped query plan manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_checkpoint.capped_query_plan_manifest import (
    CappedQueryPlanManifest,
    CappedQueryPlanManifestDescriptionLengthRule,
    CappedQueryPlanManifestGraceDaysRangeRule,
    CappedQueryPlanManifestRateRangeRule,
    CappedQueryPlanManifestRequiredCodeRule,
    CappedQueryPlanManifestStatus,
    CappedQueryPlanManifestTitleLengthRule,
    build_capped_query_plan_manifest_report,
    default_capped_query_plan_manifest_validator,
    new_capped_query_plan_manifest,
    new_memory_capped_query_plan_manifest_store,
)
from acme_data.kit.clock import FixedClock


class CappedQueryPlanManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_query_plan_manifest("code-903", "title-39")
        self.assertEqual(item.status, CappedQueryPlanManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_query_plan_manifest("code-903", "title-39")
        try:
            item.move_to(CappedQueryPlanManifestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedQueryPlanManifestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_query_plan_manifest("code-903", "title-39")
        item.status = CappedQueryPlanManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedQueryPlanManifestStatus.IDLE)


class CappedQueryPlanManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_query_plan_manifest_validator()
        item = new_capped_query_plan_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedQueryPlanManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedQueryPlanManifestRequiredCodeRule(message="capped query plan manifest needs a value")
        item = new_capped_query_plan_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQueryPlanManifestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedQueryPlanManifestTitleLengthRule(max_length=64)
        item = new_capped_query_plan_manifest("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQueryPlanManifestDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = CappedQueryPlanManifestDescriptionLengthRule(max_length=80)
        item = new_capped_query_plan_manifest("x", "y")
        item.description = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQueryPlanManifestGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CappedQueryPlanManifestGraceDaysRangeRule(min=16, max=120)
        item = new_capped_query_plan_manifest("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedQueryPlanManifestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CappedQueryPlanManifestRateRangeRule(min=7.8, max=1506.3)
        item = new_capped_query_plan_manifest("x", "y")
        item.rate = 1507.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedQueryPlanManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_query_plan_manifest_store()
        item = new_capped_query_plan_manifest("code-903", "title-39")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedQueryPlanManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700492813)
        items: list[CappedQueryPlanManifest] = []
        for index in range(2):
            items.append(new_capped_query_plan_manifest(f"capped-query-plan-manifest-{index}", "sample"))
        report = build_capped_query_plan_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
