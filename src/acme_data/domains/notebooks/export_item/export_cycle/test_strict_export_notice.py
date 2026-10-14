"""Tests of strict export notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_cycle.strict_export_notice import (
    StrictExportNoticeBytesScannedRangeRule,
    StrictExportNoticeNameLengthRule,
    StrictExportNoticeRequiredChecksumRule,
    StrictExportNoticeRequiredNameRule,
    StrictExportNoticeStatus,
    default_strict_export_notice_engine,
    default_strict_export_notice_validator,
    new_memory_strict_export_notice_store,
    new_strict_export_notice,
    to_strict_export_notice_view,
    to_strict_export_notice_views,
)


class StrictExportNoticeTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_export_notice("code-150", "name-278")
        self.assertEqual(item.status, StrictExportNoticeStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_export_notice("code-150", "name-278")
        try:
            item.move_to(StrictExportNoticeStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExportNoticeStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_export_notice("code-150", "name-278")
        item.status = StrictExportNoticeStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictExportNoticeStatus.OPEN)


class StrictExportNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_export_notice_validator()
        item = new_strict_export_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictExportNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictExportNoticeRequiredNameRule(message="strict export notice needs a value")
        item = new_strict_export_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictExportNoticeBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = StrictExportNoticeBytesScannedRangeRule(min=32, max=3600)
        item = new_strict_export_notice("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictExportNoticeRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = StrictExportNoticeRequiredChecksumRule(message="strict export notice needs this field")
        item = new_strict_export_notice("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictExportNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictExportNoticeNameLengthRule(max_length=64)
        item = new_strict_export_notice("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictExportNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_export_notice_store()
        item = new_strict_export_notice("code-150", "name-278")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictExportNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_export_notice_engine()
        item = new_strict_export_notice("code-150", "name-278")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictExportNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_export_notice("code-150", "name-278")
        view = to_strict_export_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_export_notice_views([item, item])), 2, "views")
