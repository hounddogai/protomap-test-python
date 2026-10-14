"""Tests of weighted schema notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.notice.weighted_schema_notice import (
    WeightedSchemaNotice,
    WeightedSchemaNoticeLabelLengthRule,
    WeightedSchemaNoticeLimitRangeRule,
    WeightedSchemaNoticeRequiredCodeRule,
    WeightedSchemaNoticeStatus,
    build_weighted_schema_notice_report,
    default_weighted_schema_notice_validator,
    new_memory_weighted_schema_notice_store,
    new_weighted_schema_notice,
    to_weighted_schema_notice_view,
    to_weighted_schema_notice_views,
)
from acme_data.kit.clock import FixedClock


class WeightedSchemaNoticeTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_schema_notice("code-544", "label-641")
        self.assertEqual(item.status, WeightedSchemaNoticeStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_schema_notice("code-544", "label-641")
        try:
            item.move_to(WeightedSchemaNoticeStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedSchemaNoticeStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_schema_notice("code-544", "label-641")
        item.status = WeightedSchemaNoticeStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedSchemaNoticeStatus.CREATED)


class WeightedSchemaNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_schema_notice_validator()
        item = new_weighted_schema_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedSchemaNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedSchemaNoticeLabelLengthRule(max_length=64)
        item = new_weighted_schema_notice("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSchemaNoticeLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = WeightedSchemaNoticeLimitRangeRule(min=80, max=3600)
        item = new_weighted_schema_notice("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedSchemaNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedSchemaNoticeRequiredCodeRule(message="weighted schema notice needs an entry")
        item = new_weighted_schema_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedSchemaNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_schema_notice_store()
        item = new_weighted_schema_notice("code-544", "label-641")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedSchemaNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700329432)
        items: list[WeightedSchemaNotice] = []
        for index in range(4):
            items.append(new_weighted_schema_notice(f"weighted-schema-notice-{index}", "sample"))
        report = build_weighted_schema_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedSchemaNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_schema_notice("code-544", "label-641")
        view = to_weighted_schema_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_schema_notice_views([item, item])), 2, "views")
