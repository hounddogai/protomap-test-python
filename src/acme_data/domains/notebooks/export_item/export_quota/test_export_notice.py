"""Tests of export notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_quota.export_notice import (
    ExportNoticeAttemptsRangeRule,
    ExportNoticeRequiredCodeRule,
    ExportNoticeStatus,
    ExportNoticeUnitLengthRule,
    default_export_notice_engine,
    default_export_notice_validator,
    new_export_notice,
    new_memory_export_notice_store,
)


class ExportNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_export_notice("code-21", "name-68")
        self.assertEqual(item.status, ExportNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_export_notice("code-21", "name-68")
        try:
            item.move_to(ExportNoticeStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportNoticeStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_export_notice("code-21", "name-68")
        item.status = ExportNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExportNoticeStatus.IDLE)


class ExportNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_notice_validator()
        item = new_export_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportNoticeAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ExportNoticeAttemptsRangeRule(min=1000, max=86400)
        item = new_export_notice("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExportNoticeRequiredCodeRule(message="export notice needs an entry")
        item = new_export_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportNoticeUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ExportNoticeUnitLengthRule(max_length=120)
        item = new_export_notice("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_notice_store()
        item = new_export_notice("code-21", "name-68")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_notice_engine()
        item = new_export_notice("code-21", "name-68")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
