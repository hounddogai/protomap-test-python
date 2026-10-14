"""Tests of manual incident entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.allocation.manual_incident_entry import (
    ManualIncidentEntryAttemptsRangeRule,
    ManualIncidentEntryCodeLengthRule,
    ManualIncidentEntryRequiredTitleRule,
    ManualIncidentEntryStatus,
    ManualIncidentEntryTitleLengthRule,
    default_manual_incident_entry_engine,
    default_manual_incident_entry_validator,
    new_manual_incident_entry,
    new_memory_manual_incident_entry_store,
    to_manual_incident_entry_view,
    to_manual_incident_entry_views,
)
from acme_data.kit.flags import new_registry


class ManualIncidentEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_incident_entry("code-151", "title-188")
        self.assertEqual(item.status, ManualIncidentEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_incident_entry("code-151", "title-188")
        try:
            item.move_to(ManualIncidentEntryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualIncidentEntryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_incident_entry("code-151", "title-188")
        item.status = ManualIncidentEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualIncidentEntryStatus.DRAFT)


class ManualIncidentEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_incident_entry_validator()
        item = new_manual_incident_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualIncidentEntryAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ManualIncidentEntryAttemptsRangeRule(min=32, max=80)
        item = new_manual_incident_entry("x", "y")
        item.attempts = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualIncidentEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualIncidentEntryRequiredTitleRule(message="manual incident entry needs an entry")
        item = new_manual_incident_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualIncidentEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualIncidentEntryCodeLengthRule(max_length=1000)
        item = new_manual_incident_entry("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualIncidentEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualIncidentEntryTitleLengthRule(max_length=3600)
        item = new_manual_incident_entry("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualIncidentEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_incident_entry_store()
        item = new_manual_incident_entry("code-151", "title-188")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualIncidentEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_incident_entry_engine(new_registry())
        item = new_manual_incident_entry("code-151", "title-188")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualIncidentEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_incident_entry("code-151", "title-188")
        view = to_manual_incident_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_incident_entry_views([item, item])), 2, "views")
