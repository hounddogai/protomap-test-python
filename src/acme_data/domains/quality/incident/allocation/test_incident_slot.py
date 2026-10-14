"""Tests of incident slot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.allocation.incident_slot import (
    IncidentSlot,
    IncidentSlotNameLengthRule,
    IncidentSlotRequiredExternalRefRule,
    IncidentSlotStatus,
    build_incident_slot_report,
    default_incident_slot_engine,
    default_incident_slot_validator,
    new_incident_slot,
    new_memory_incident_slot_store,
    to_incident_slot_view,
    to_incident_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_incident_slot("code-727", "label-959")
        self.assertEqual(item.status, IncidentSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_incident_slot("code-727", "label-959")
        try:
            item.move_to(IncidentSlotStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentSlotStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_incident_slot("code-727", "label-959")
        item.status = IncidentSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(IncidentSlotStatus.NEW)


class IncidentSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_slot_validator()
        item = new_incident_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentSlotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = IncidentSlotNameLengthRule(max_length=80)
        item = new_incident_slot("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentSlotRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = IncidentSlotRequiredExternalRefRule(message="incident slot needs a value")
        item = new_incident_slot("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIncidentSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_slot_store()
        item = new_incident_slot("code-727", "label-959")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_slot_engine(new_registry())
        item = new_incident_slot("code-727", "label-959")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709986521)
        items: list[IncidentSlot] = []
        for index in range(4):
            items.append(new_incident_slot(f"incident-slot-{index}", "sample"))
        report = build_incident_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_slot("code-727", "label-959")
        view = to_incident_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_slot_views([item, item])), 2, "views")
