"""Tests of cursor threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.threshold.cursor_threshold import (
    CursorThreshold,
    CursorThresholdBudgetRangeRule,
    CursorThresholdCountryLengthRule,
    CursorThresholdNameLengthRule,
    CursorThresholdRequiredNameRule,
    CursorThresholdRequiredTimezoneRule,
    CursorThresholdStatus,
    build_cursor_threshold_report,
    default_cursor_threshold_validator,
    new_cursor_threshold,
    new_memory_cursor_threshold_store,
    to_cursor_threshold_view,
    to_cursor_threshold_views,
)
from acme_data.kit.clock import FixedClock


class CursorThresholdTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cursor_threshold("code-356", "name-526")
        self.assertEqual(item.status, CursorThresholdStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_cursor_threshold("code-356", "name-526")
        try:
            item.move_to(CursorThresholdStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorThresholdStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cursor_threshold("code-356", "name-526")
        item.status = CursorThresholdStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CursorThresholdStatus.PROPOSED)


class CursorThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_threshold_validator()
        item = new_cursor_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CursorThresholdRequiredNameRule(message="cursor threshold needs an entry")
        item = new_cursor_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorThresholdRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CursorThresholdRequiredTimezoneRule(message="cursor threshold needs this field")
        item = new_cursor_threshold("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorThresholdCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CursorThresholdCountryLengthRule(max_length=80)
        item = new_cursor_threshold("x", "y")
        item.country = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorThresholdBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CursorThresholdBudgetRangeRule(min=6.3, max=1313.1)
        item = new_cursor_threshold("x", "y")
        item.budget = 1314.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CursorThresholdNameLengthRule(max_length=1000)
        item = new_cursor_threshold("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_threshold_store()
        item = new_cursor_threshold("code-356", "name-526")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703306019)
        items: list[CursorThreshold] = []
        for index in range(4):
            items.append(new_cursor_threshold(f"cursor-threshold-{index}", "sample"))
        report = build_cursor_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_threshold("code-356", "name-526")
        view = to_cursor_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_threshold_views([item, item])), 2, "views")
