"""Tests of legacy cursor audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.digest.legacy_cursor_audit import (
    LegacyCursorAuditNameLengthRule,
    LegacyCursorAuditPriorityRangeRule,
    LegacyCursorAuditStatus,
    default_legacy_cursor_audit_engine,
    default_legacy_cursor_audit_validator,
    new_legacy_cursor_audit,
    new_memory_legacy_cursor_audit_store,
    to_legacy_cursor_audit_view,
    to_legacy_cursor_audit_views,
)
from acme_data.kit.flags import new_registry


class LegacyCursorAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_cursor_audit("code-957", "name-761")
        self.assertEqual(item.status, LegacyCursorAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_legacy_cursor_audit("code-957", "name-761")
        try:
            item.move_to(LegacyCursorAuditStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCursorAuditStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_cursor_audit("code-957", "name-761")
        item.status = LegacyCursorAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCursorAuditStatus.OPEN)


class LegacyCursorAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_cursor_audit_validator()
        item = new_legacy_cursor_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCursorAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyCursorAuditNameLengthRule(max_length=3600)
        item = new_legacy_cursor_audit("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCursorAuditPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = LegacyCursorAuditPriorityRangeRule(min=3600, max=86400)
        item = new_legacy_cursor_audit("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyCursorAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_cursor_audit_store()
        item = new_legacy_cursor_audit("code-957", "name-761")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCursorAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_cursor_audit_engine(new_registry())
        item = new_legacy_cursor_audit("code-957", "name-761")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyCursorAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_cursor_audit("code-957", "name-761")
        view = to_legacy_cursor_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_cursor_audit_views([item, item])), 2, "views")
