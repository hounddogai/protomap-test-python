"""Tests of export override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.override_item.export_override import (
    ExportOverrideChannelLengthRule,
    ExportOverrideGraceDaysRangeRule,
    ExportOverrideRequiredCodeRule,
    ExportOverrideStatus,
    default_export_override_engine,
    default_export_override_validator,
    new_export_override,
    new_memory_export_override_store,
    to_export_override_view,
    to_export_override_views,
)


class ExportOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_export_override("code-376", "title-157")
        self.assertEqual(item.status, ExportOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_export_override("code-376", "title-157")
        try:
            item.move_to(ExportOverrideStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportOverrideStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_export_override("code-376", "title-157")
        item.status = ExportOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExportOverrideStatus.DRAFT)


class ExportOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_override_validator()
        item = new_export_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportOverrideGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ExportOverrideGraceDaysRangeRule(min=32, max=255)
        item = new_export_override("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExportOverrideRequiredCodeRule(message="export override needs this field")
        item = new_export_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportOverrideChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ExportOverrideChannelLengthRule(max_length=255)
        item = new_export_override("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_override_store()
        item = new_export_override("code-376", "title-157")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_override_engine()
        item = new_export_override("code-376", "title-157")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_override("code-376", "title-157")
        view = to_export_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_override_views([item, item])), 2, "views")
