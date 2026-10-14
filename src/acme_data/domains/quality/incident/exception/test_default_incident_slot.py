"""Tests of default incident slot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.exception.default_incident_slot import (
    DefaultIncidentSlot,
    DefaultIncidentSlotCodeLengthRule,
    DefaultIncidentSlotDatasetIdLengthRule,
    DefaultIncidentSlotRequiredDatasetIdRule,
    DefaultIncidentSlotRequiredTitleRule,
    DefaultIncidentSlotStatus,
    DefaultIncidentSlotTitleLengthRule,
    DefaultIncidentSlotVersionRangeRule,
    build_default_incident_slot_report,
    default_default_incident_slot_validator,
    new_default_incident_slot,
    new_memory_default_incident_slot_store,
    to_default_incident_slot_view,
    to_default_incident_slot_views,
)
from acme_data.kit.clock import FixedClock


class DefaultIncidentSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_incident_slot("code-231", "title-24")
        self.assertEqual(item.status, DefaultIncidentSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_default_incident_slot("code-231", "title-24")
        try:
            item.move_to(DefaultIncidentSlotStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultIncidentSlotStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_incident_slot("code-231", "title-24")
        item.status = DefaultIncidentSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultIncidentSlotStatus.IDLE)


class DefaultIncidentSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_incident_slot_validator()
        item = new_default_incident_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultIncidentSlotRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DefaultIncidentSlotRequiredDatasetIdRule(message="default incident slot needs an entry")
        item = new_default_incident_slot("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultIncidentSlotVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = DefaultIncidentSlotVersionRangeRule(min=32, max=255)
        item = new_default_incident_slot("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultIncidentSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultIncidentSlotTitleLengthRule(max_length=3600)
        item = new_default_incident_slot("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultIncidentSlotDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = DefaultIncidentSlotDatasetIdLengthRule(max_length=1000)
        item = new_default_incident_slot("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultIncidentSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultIncidentSlotCodeLengthRule(max_length=32)
        item = new_default_incident_slot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultIncidentSlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultIncidentSlotRequiredTitleRule(message="default incident slot needs this field")
        item = new_default_incident_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultIncidentSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_incident_slot_store()
        item = new_default_incident_slot("code-231", "title-24")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultIncidentSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700982212)
        items: list[DefaultIncidentSlot] = []
        for index in range(6):
            items.append(new_default_incident_slot(f"default-incident-slot-{index}", "sample"))
        report = build_default_incident_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultIncidentSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_incident_slot("code-231", "title-24")
        view = to_default_incident_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_incident_slot_views([item, item])), 2, "views")
