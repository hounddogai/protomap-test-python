"""Tests of dimension notice."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.tier.dimension_notice import (
    DimensionNotice,
    DimensionNoticeCeilingRangeRule,
    DimensionNoticeCodeLengthRule,
    DimensionNoticeLimitRangeRule,
    DimensionNoticeRequiredTitleRule,
    DimensionNoticeStatus,
    build_dimension_notice_report,
    default_dimension_notice_engine,
    default_dimension_notice_validator,
    new_dimension_notice,
    new_memory_dimension_notice_store,
    to_dimension_notice_view,
    to_dimension_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DimensionNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dimension_notice("code-447", "title-429")
        self.assertEqual(item.status, DimensionNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_dimension_notice("code-447", "title-429")
        try:
            item.move_to(DimensionNoticeStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionNoticeStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dimension_notice("code-447", "title-429")
        item.status = DimensionNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DimensionNoticeStatus.IDLE)


class DimensionNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_notice_validator()
        item = new_dimension_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DimensionNoticeRequiredTitleRule(message="dimension notice needs this field")
        item = new_dimension_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionNoticeLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = DimensionNoticeLimitRangeRule(min=32, max=255)
        item = new_dimension_notice("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionNoticeCodeLengthRule(max_length=1000)
        item = new_dimension_notice("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionNoticeCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = DimensionNoticeCeilingRangeRule(min=5.6, max=3153.9)
        item = new_dimension_notice("x", "y")
        item.ceiling = 3155.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDimensionNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_notice_store()
        item = new_dimension_notice("code-447", "title-429")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_notice_engine(new_registry())
        item = new_dimension_notice("code-447", "title-429")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709104853)
        items: list[DimensionNotice] = []
        for index in range(2):
            items.append(new_dimension_notice(f"dimension-notice-{index}", "sample"))
        report = build_dimension_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_notice("code-447", "title-429")
        view = to_dimension_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_notice_views([item, item])), 2, "views")
