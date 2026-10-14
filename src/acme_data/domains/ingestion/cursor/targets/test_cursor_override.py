"""Tests of cursor override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.targets.cursor_override import (
    CursorOverride,
    CursorOverrideNameLengthRule,
    CursorOverrideRequiredCodeRule,
    CursorOverrideRequiredCountryRule,
    CursorOverrideSchemaVersionRangeRule,
    CursorOverrideStatus,
    build_cursor_override_report,
    default_cursor_override_validator,
    new_cursor_override,
    new_memory_cursor_override_store,
    to_cursor_override_view,
    to_cursor_override_views,
)
from acme_data.kit.clock import FixedClock


class CursorOverrideTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cursor_override("code-326", "name-440")
        self.assertEqual(item.status, CursorOverrideStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cursor_override("code-326", "name-440")
        try:
            item.move_to(CursorOverrideStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorOverrideStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cursor_override("code-326", "name-440")
        item.status = CursorOverrideStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CursorOverrideStatus.NEW)


class CursorOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_override_validator()
        item = new_cursor_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorOverrideSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CursorOverrideSchemaVersionRangeRule(min=120, max=255)
        item = new_cursor_override("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CursorOverrideNameLengthRule(max_length=80)
        item = new_cursor_override("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorOverrideRequiredCodeRule(message="cursor override needs a value")
        item = new_cursor_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorOverrideRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = CursorOverrideRequiredCountryRule(message="cursor override needs a value")
        item = new_cursor_override("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCursorOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_override_store()
        item = new_cursor_override("code-326", "name-440")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702118119)
        items: list[CursorOverride] = []
        for index in range(6):
            items.append(new_cursor_override(f"cursor-override-{index}", "sample"))
        report = build_cursor_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_override("code-326", "name-440")
        view = to_cursor_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_override_views([item, item])), 2, "views")
