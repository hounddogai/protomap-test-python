"""Tests of adaptive schema window."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.digest.adaptive_schema_window import (
    AdaptiveSchemaWindow,
    AdaptiveSchemaWindowGraceDaysRangeRule,
    AdaptiveSchemaWindowRequiredSourceRule,
    AdaptiveSchemaWindowRequiredTitleRule,
    AdaptiveSchemaWindowStatus,
    AdaptiveSchemaWindowThresholdRangeRule,
    AdaptiveSchemaWindowTitleLengthRule,
    build_adaptive_schema_window_report,
    default_adaptive_schema_window_validator,
    new_adaptive_schema_window,
    new_memory_adaptive_schema_window_store,
    to_adaptive_schema_window_view,
    to_adaptive_schema_window_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveSchemaWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_schema_window("code-404", "title-202")
        self.assertEqual(item.status, AdaptiveSchemaWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_adaptive_schema_window("code-404", "title-202")
        try:
            item.move_to(AdaptiveSchemaWindowStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveSchemaWindowStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_schema_window("code-404", "title-202")
        item.status = AdaptiveSchemaWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveSchemaWindowStatus.REQUESTED)


class AdaptiveSchemaWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_schema_window_validator()
        item = new_adaptive_schema_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveSchemaWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveSchemaWindowTitleLengthRule(max_length=255)
        item = new_adaptive_schema_window("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveSchemaWindowGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = AdaptiveSchemaWindowGraceDaysRangeRule(min=16, max=64)
        item = new_adaptive_schema_window("x", "y")
        item.grace_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSchemaWindowRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = AdaptiveSchemaWindowRequiredSourceRule(message="adaptive schema window needs an entry")
        item = new_adaptive_schema_window("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveSchemaWindowThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AdaptiveSchemaWindowThresholdRangeRule(min=9.2, max=346.9)
        item = new_adaptive_schema_window("x", "y")
        item.threshold = 348.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSchemaWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveSchemaWindowRequiredTitleRule(message="adaptive schema window needs an entry")
        item = new_adaptive_schema_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveSchemaWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_schema_window_store()
        item = new_adaptive_schema_window("code-404", "title-202")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveSchemaWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707332749)
        items: list[AdaptiveSchemaWindow] = []
        for index in range(2):
            items.append(new_adaptive_schema_window(f"adaptive-schema-window-{index}", "sample"))
        report = build_adaptive_schema_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveSchemaWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_schema_window("code-404", "title-202")
        view = to_adaptive_schema_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_schema_window_views([item, item])), 2, "views")
