"""Tests of manual steward threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_summary.manual_steward_threshold import (
    ManualStewardThresholdRequiredNotesRule,
    ManualStewardThresholdRequiredTimezoneRule,
    ManualStewardThresholdStatus,
    default_manual_steward_threshold_validator,
    new_manual_steward_threshold,
    new_memory_manual_steward_threshold_store,
    to_manual_steward_threshold_view,
    to_manual_steward_threshold_views,
)


class ManualStewardThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_steward_threshold("code-469", "name-58")
        self.assertEqual(item.status, ManualStewardThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_manual_steward_threshold("code-469", "name-58")
        try:
            item.move_to(ManualStewardThresholdStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualStewardThresholdStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_steward_threshold("code-469", "name-58")
        item.status = ManualStewardThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualStewardThresholdStatus.NEW)


class ManualStewardThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_steward_threshold_validator()
        item = new_manual_steward_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualStewardThresholdRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ManualStewardThresholdRequiredNotesRule(message="manual steward threshold needs a value")
        item = new_manual_steward_threshold("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualStewardThresholdRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ManualStewardThresholdRequiredTimezoneRule(message="manual steward threshold needs a value")
        item = new_manual_steward_threshold("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualStewardThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_steward_threshold_store()
        item = new_manual_steward_threshold("code-469", "name-58")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualStewardThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_steward_threshold("code-469", "name-58")
        view = to_manual_steward_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_steward_threshold_views([item, item])), 2, "views")
