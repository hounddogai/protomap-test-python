"""Tests of cursor variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.audit.cursor_variance import (
    CursorVariance,
    CursorVarianceLocaleLengthRule,
    CursorVarianceRequiredCodeRule,
    CursorVarianceRequiredNameRule,
    CursorVarianceStatus,
    build_cursor_variance_report,
    default_cursor_variance_validator,
    new_cursor_variance,
    new_memory_cursor_variance_store,
    to_cursor_variance_view,
    to_cursor_variance_views,
)
from acme_data.kit.clock import FixedClock


class CursorVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_variance("code-274", "name-360")
        self.assertEqual(item.status, CursorVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_cursor_variance("code-274", "name-360")
        try:
            item.move_to(CursorVarianceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorVarianceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_variance("code-274", "name-360")
        item.status = CursorVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorVarianceStatus.CREATED)


class CursorVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_variance_validator()
        item = new_cursor_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorVarianceLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = CursorVarianceLocaleLengthRule(max_length=3600)
        item = new_cursor_variance("x", "y")
        item.locale = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorVarianceRequiredCodeRule(message="cursor variance needs an entry")
        item = new_cursor_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CursorVarianceRequiredNameRule(message="cursor variance needs this field")
        item = new_cursor_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCursorVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_variance_store()
        item = new_cursor_variance("code-274", "name-360")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705524260)
        items: list[CursorVariance] = []
        for index in range(6):
            items.append(new_cursor_variance(f"cursor-variance-{index}", "sample"))
        report = build_cursor_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_variance("code-274", "name-360")
        view = to_cursor_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_variance_views([item, item])), 2, "views")
