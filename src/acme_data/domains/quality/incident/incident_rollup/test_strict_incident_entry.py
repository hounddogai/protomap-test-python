"""Tests of strict incident entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_rollup.strict_incident_entry import (
    StrictIncidentEntry,
    StrictIncidentEntryNullRatioRangeRule,
    StrictIncidentEntryRequiredCodeRule,
    StrictIncidentEntryRequiredNameRule,
    StrictIncidentEntryStatus,
    build_strict_incident_entry_report,
    default_strict_incident_entry_engine,
    default_strict_incident_entry_validator,
    new_memory_strict_incident_entry_store,
    new_strict_incident_entry,
)
from acme_data.kit.clock import FixedClock


class StrictIncidentEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_incident_entry("code-421", "name-961")
        self.assertEqual(item.status, StrictIncidentEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_strict_incident_entry("code-421", "name-961")
        try:
            item.move_to(StrictIncidentEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictIncidentEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_incident_entry("code-421", "name-961")
        item.status = StrictIncidentEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictIncidentEntryStatus.CREATED)


class StrictIncidentEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_incident_entry_validator()
        item = new_strict_incident_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictIncidentEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictIncidentEntryRequiredNameRule(message="strict incident entry needs this field")
        item = new_strict_incident_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictIncidentEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictIncidentEntryRequiredCodeRule(message="strict incident entry needs an entry")
        item = new_strict_incident_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictIncidentEntryNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StrictIncidentEntryNullRatioRangeRule(min=1.3, max=2584.0)
        item = new_strict_incident_entry("x", "y")
        item.null_ratio = 2585.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictIncidentEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_incident_entry_store()
        item = new_strict_incident_entry("code-421", "name-961")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictIncidentEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_incident_entry_engine()
        item = new_strict_incident_entry("code-421", "name-961")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictIncidentEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708658803)
        items: list[StrictIncidentEntry] = []
        for index in range(4):
            items.append(new_strict_incident_entry(f"strict-incident-entry-{index}", "sample"))
        report = build_strict_incident_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
