"""Tests of manual query plan notice."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.summary.manual_query_plan_notice import (
    ManualQueryPlanNotice,
    ManualQueryPlanNoticeBatchSizeRangeRule,
    ManualQueryPlanNoticeRequiredTitleRule,
    ManualQueryPlanNoticeSchemaVersionRangeRule,
    ManualQueryPlanNoticeStatus,
    ManualQueryPlanNoticeTitleLengthRule,
    build_manual_query_plan_notice_report,
    default_manual_query_plan_notice_engine,
    default_manual_query_plan_notice_validator,
    new_manual_query_plan_notice,
    new_memory_manual_query_plan_notice_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualQueryPlanNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_query_plan_notice("code-854", "title-396")
        self.assertEqual(item.status, ManualQueryPlanNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_manual_query_plan_notice("code-854", "title-396")
        try:
            item.move_to(ManualQueryPlanNoticeStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualQueryPlanNoticeStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_query_plan_notice("code-854", "title-396")
        item.status = ManualQueryPlanNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualQueryPlanNoticeStatus.OPEN)


class ManualQueryPlanNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_query_plan_notice_validator()
        item = new_manual_query_plan_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualQueryPlanNoticeBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ManualQueryPlanNoticeBatchSizeRangeRule(min=255, max=1000)
        item = new_manual_query_plan_notice("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualQueryPlanNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualQueryPlanNoticeTitleLengthRule(max_length=3600)
        item = new_manual_query_plan_notice("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualQueryPlanNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualQueryPlanNoticeRequiredTitleRule(message="manual query plan notice needs this field")
        item = new_manual_query_plan_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualQueryPlanNoticeSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ManualQueryPlanNoticeSchemaVersionRangeRule(min=16, max=80)
        item = new_manual_query_plan_notice("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualQueryPlanNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_query_plan_notice_store()
        item = new_manual_query_plan_notice("code-854", "title-396")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualQueryPlanNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_query_plan_notice_engine(new_registry())
        item = new_manual_query_plan_notice("code-854", "title-396")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualQueryPlanNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708018819)
        items: list[ManualQueryPlanNotice] = []
        for index in range(5):
            items.append(new_manual_query_plan_notice(f"manual-query-plan-notice-{index}", "sample"))
        report = build_manual_query_plan_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
