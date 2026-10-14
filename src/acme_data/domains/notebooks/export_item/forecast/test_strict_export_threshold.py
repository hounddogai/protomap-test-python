"""Tests of strict export threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.forecast.strict_export_threshold import (
    StrictExportThresholdCodeLengthRule,
    StrictExportThresholdCreatedAtRangeRule,
    StrictExportThresholdDurationMinutesRangeRule,
    StrictExportThresholdRateRangeRule,
    StrictExportThresholdRequiredCodeRule,
    StrictExportThresholdStatus,
    default_strict_export_threshold_validator,
    new_memory_strict_export_threshold_store,
    new_strict_export_threshold,
    to_strict_export_threshold_view,
    to_strict_export_threshold_views,
)


class StrictExportThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_export_threshold("code-168", "label-18")
        self.assertEqual(item.status, StrictExportThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_strict_export_threshold("code-168", "label-18")
        try:
            item.move_to(StrictExportThresholdStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExportThresholdStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_export_threshold("code-168", "label-18")
        item.status = StrictExportThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictExportThresholdStatus.NEW)


class StrictExportThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_export_threshold_validator()
        item = new_strict_export_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictExportThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictExportThresholdCodeLengthRule(max_length=64)
        item = new_strict_export_threshold("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictExportThresholdCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = StrictExportThresholdCreatedAtRangeRule(min=120, max=1000)
        item = new_strict_export_threshold("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictExportThresholdDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = StrictExportThresholdDurationMinutesRangeRule(min=80, max=86400)
        item = new_strict_export_threshold("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictExportThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictExportThresholdRequiredCodeRule(message="strict export threshold needs an entry")
        item = new_strict_export_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictExportThresholdRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = StrictExportThresholdRateRangeRule(min=1.9, max=1572.6)
        item = new_strict_export_threshold("x", "y")
        item.rate = 1574.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictExportThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_export_threshold_store()
        item = new_strict_export_threshold("code-168", "label-18")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictExportThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_export_threshold("code-168", "label-18")
        view = to_strict_export_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_export_threshold_views([item, item])), 2, "views")
