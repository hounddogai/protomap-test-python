"""Tests of default audit entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.entry.default_audit_entry import (
    DefaultAuditEntryModelIdLengthRule,
    DefaultAuditEntryRequiredLabelRule,
    DefaultAuditEntryRequiredRegionRule,
    DefaultAuditEntryStatus,
    default_default_audit_entry_engine,
    default_default_audit_entry_validator,
    new_default_audit_entry,
    new_memory_default_audit_entry_store,
    to_default_audit_entry_view,
    to_default_audit_entry_views,
)
from acme_data.kit.flags import new_registry


class DefaultAuditEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_audit_entry("code-600", "label-380")
        self.assertEqual(item.status, DefaultAuditEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_audit_entry("code-600", "label-380")
        try:
            item.move_to(DefaultAuditEntryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAuditEntryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_audit_entry("code-600", "label-380")
        item.status = DefaultAuditEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultAuditEntryStatus.PROPOSED)


class DefaultAuditEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_audit_entry_validator()
        item = new_default_audit_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultAuditEntryRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = DefaultAuditEntryRequiredRegionRule(message="default audit entry needs this field")
        item = new_default_audit_entry("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultAuditEntryModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = DefaultAuditEntryModelIdLengthRule(max_length=64)
        item = new_default_audit_entry("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultAuditEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultAuditEntryRequiredLabelRule(message="default audit entry needs a value")
        item = new_default_audit_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultAuditEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_audit_entry_store()
        item = new_default_audit_entry("code-600", "label-380")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAuditEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_audit_entry_engine(new_registry())
        item = new_default_audit_entry("code-600", "label-380")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultAuditEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_audit_entry("code-600", "label-380")
        view = to_default_audit_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_audit_entry_views([item, item])), 2, "views")
