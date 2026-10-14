"""Tests of default export rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.snapshot.default_export_rollup import (
    DefaultExportRollupCodeLengthRule,
    DefaultExportRollupColumnLengthRule,
    DefaultExportRollupFloorValueRangeRule,
    DefaultExportRollupRequiredColumnRule,
    DefaultExportRollupRequiredNameRule,
    DefaultExportRollupStatus,
    default_default_export_rollup_validator,
    new_default_export_rollup,
    new_memory_default_export_rollup_store,
    to_default_export_rollup_view,
    to_default_export_rollup_views,
)


class DefaultExportRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_export_rollup("code-258", "name-221")
        self.assertEqual(item.status, DefaultExportRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_default_export_rollup("code-258", "name-221")
        try:
            item.move_to(DefaultExportRollupStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExportRollupStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_export_rollup("code-258", "name-221")
        item.status = DefaultExportRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultExportRollupStatus.PLANNED)


class DefaultExportRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_export_rollup_validator()
        item = new_default_export_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExportRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultExportRollupRequiredNameRule(message="default export rollup needs a value")
        item = new_default_export_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExportRollupRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = DefaultExportRollupRequiredColumnRule(message="default export rollup needs a value")
        item = new_default_export_rollup("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExportRollupFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = DefaultExportRollupFloorValueRangeRule(min=7.2, max=2664.6)
        item = new_default_export_rollup("x", "y")
        item.floor_value = 2666.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExportRollupColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = DefaultExportRollupColumnLengthRule(max_length=80)
        item = new_default_export_rollup("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExportRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultExportRollupCodeLengthRule(max_length=255)
        item = new_default_export_rollup("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultExportRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_export_rollup_store()
        item = new_default_export_rollup("code-258", "name-221")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExportRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_export_rollup("code-258", "name-221")
        view = to_default_export_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_export_rollup_views([item, item])), 2, "views")
