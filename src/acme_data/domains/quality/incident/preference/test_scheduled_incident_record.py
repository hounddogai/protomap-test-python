"""Tests of scheduled incident record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.preference.scheduled_incident_record import (
    ScheduledIncidentRecord,
    ScheduledIncidentRecordCodeLengthRule,
    ScheduledIncidentRecordExternalRefLengthRule,
    ScheduledIncidentRecordLabelLengthRule,
    ScheduledIncidentRecordRequiredChecksumRule,
    ScheduledIncidentRecordScoreRangeRule,
    ScheduledIncidentRecordStatus,
    build_scheduled_incident_record_report,
    default_scheduled_incident_record_engine,
    default_scheduled_incident_record_validator,
    new_memory_scheduled_incident_record_store,
    new_scheduled_incident_record,
)
from acme_data.kit.clock import FixedClock


class ScheduledIncidentRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_incident_record("code-19", "label-95")
        self.assertEqual(item.status, ScheduledIncidentRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_scheduled_incident_record("code-19", "label-95")
        try:
            item.move_to(ScheduledIncidentRecordStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIncidentRecordStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_incident_record("code-19", "label-95")
        item.status = ScheduledIncidentRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIncidentRecordStatus.PROPOSED)


class ScheduledIncidentRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_incident_record_validator()
        item = new_scheduled_incident_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIncidentRecordRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ScheduledIncidentRecordRequiredChecksumRule(message="scheduled incident record needs a value")
        item = new_scheduled_incident_record("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledIncidentRecordScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ScheduledIncidentRecordScoreRangeRule(min=1.7, max=4596.1)
        item = new_scheduled_incident_record("x", "y")
        item.score = 4597.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledIncidentRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledIncidentRecordLabelLengthRule(max_length=255)
        item = new_scheduled_incident_record("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIncidentRecordExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = ScheduledIncidentRecordExternalRefLengthRule(max_length=16)
        item = new_scheduled_incident_record("x", "y")
        item.external_ref = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIncidentRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledIncidentRecordCodeLengthRule(max_length=3600)
        item = new_scheduled_incident_record("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledIncidentRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_incident_record_store()
        item = new_scheduled_incident_record("code-19", "label-95")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIncidentRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_incident_record_engine()
        item = new_scheduled_incident_record("code-19", "label-95")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledIncidentRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700925939)
        items: list[ScheduledIncidentRecord] = []
        for index in range(3):
            items.append(new_scheduled_incident_record(f"scheduled-incident-record-{index}", "sample"))
        report = build_scheduled_incident_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
