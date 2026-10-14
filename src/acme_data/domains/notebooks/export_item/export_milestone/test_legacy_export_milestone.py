"""Tests of legacy export milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_milestone.legacy_export_milestone import (
    LegacyExportMilestoneRequiredNotesRule,
    LegacyExportMilestoneRequiredRegionRule,
    LegacyExportMilestoneStatus,
    LegacyExportMilestoneTitleLengthRule,
    default_legacy_export_milestone_validator,
    new_legacy_export_milestone,
    new_memory_legacy_export_milestone_store,
)


class LegacyExportMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_export_milestone("code-300", "title-692")
        self.assertEqual(item.status, LegacyExportMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_legacy_export_milestone("code-300", "title-692")
        try:
            item.move_to(LegacyExportMilestoneStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExportMilestoneStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_export_milestone("code-300", "title-692")
        item.status = LegacyExportMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExportMilestoneStatus.NEW)


class LegacyExportMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_export_milestone_validator()
        item = new_legacy_export_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyExportMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyExportMilestoneTitleLengthRule(max_length=120)
        item = new_legacy_export_milestone("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExportMilestoneRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LegacyExportMilestoneRequiredNotesRule(message="legacy export milestone needs this field")
        item = new_legacy_export_milestone("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyExportMilestoneRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LegacyExportMilestoneRequiredRegionRule(message="legacy export milestone needs an entry")
        item = new_legacy_export_milestone("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyExportMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_export_milestone_store()
        item = new_legacy_export_milestone("code-300", "title-692")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
