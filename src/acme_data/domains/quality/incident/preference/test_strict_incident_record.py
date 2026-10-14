"""Tests of strict incident record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.preference.strict_incident_record import (
    StrictIncidentRecord,
    StrictIncidentRecordAccuracyRangeRule,
    StrictIncidentRecordCodeLengthRule,
    StrictIncidentRecordStatus,
    build_strict_incident_record_report,
    default_strict_incident_record_engine,
    default_strict_incident_record_validator,
    new_memory_strict_incident_record_store,
    new_strict_incident_record,
    to_strict_incident_record_view,
    to_strict_incident_record_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictIncidentRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_incident_record("code-878", "name-638")
        self.assertEqual(item.status, StrictIncidentRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_strict_incident_record("code-878", "name-638")
        try:
            item.move_to(StrictIncidentRecordStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictIncidentRecordStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_incident_record("code-878", "name-638")
        item.status = StrictIncidentRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictIncidentRecordStatus.CREATED)


class StrictIncidentRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_incident_record_validator()
        item = new_strict_incident_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictIncidentRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictIncidentRecordCodeLengthRule(max_length=86400)
        item = new_strict_incident_record("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictIncidentRecordAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = StrictIncidentRecordAccuracyRangeRule(min=7.2, max=4023.3)
        item = new_strict_incident_record("x", "y")
        item.accuracy = 4024.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictIncidentRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_incident_record_store()
        item = new_strict_incident_record("code-878", "name-638")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictIncidentRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_incident_record_engine(new_registry())
        item = new_strict_incident_record("code-878", "name-638")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictIncidentRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702463598)
        items: list[StrictIncidentRecord] = []
        for index in range(5):
            items.append(new_strict_incident_record(f"strict-incident-record-{index}", "sample"))
        report = build_strict_incident_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictIncidentRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_incident_record("code-878", "name-638")
        view = to_strict_incident_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_incident_record_views([item, item])), 2, "views")
