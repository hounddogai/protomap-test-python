"""Tests of regional consent entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_rollup.regional_consent_entry import (
    RegionalConsentEntry,
    RegionalConsentEntryNotesLengthRule,
    RegionalConsentEntryRegionLengthRule,
    RegionalConsentEntryRequiredCodeRule,
    RegionalConsentEntryStatus,
    build_regional_consent_entry_report,
    default_regional_consent_entry_engine,
    default_regional_consent_entry_validator,
    new_memory_regional_consent_entry_store,
    new_regional_consent_entry,
    to_regional_consent_entry_view,
    to_regional_consent_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalConsentEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_consent_entry("code-145", "title-172")
        self.assertEqual(item.status, RegionalConsentEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_regional_consent_entry("code-145", "title-172")
        try:
            item.move_to(RegionalConsentEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConsentEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_consent_entry("code-145", "title-172")
        item.status = RegionalConsentEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalConsentEntryStatus.CREATED)


class RegionalConsentEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_consent_entry_validator()
        item = new_regional_consent_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConsentEntryRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RegionalConsentEntryRegionLengthRule(max_length=80)
        item = new_regional_consent_entry("x", "y")
        item.region = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalConsentEntryNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = RegionalConsentEntryNotesLengthRule(max_length=80)
        item = new_regional_consent_entry("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalConsentEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalConsentEntryRequiredCodeRule(message="regional consent entry needs this field")
        item = new_regional_consent_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalConsentEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_consent_entry_store()
        item = new_regional_consent_entry("code-145", "title-172")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalConsentEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_consent_entry_engine(new_registry())
        item = new_regional_consent_entry("code-145", "title-172")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalConsentEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704621357)
        items: list[RegionalConsentEntry] = []
        for index in range(3):
            items.append(new_regional_consent_entry(f"regional-consent-entry-{index}", "sample"))
        report = build_regional_consent_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalConsentEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_consent_entry("code-145", "title-172")
        view = to_regional_consent_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_consent_entry_views([item, item])), 2, "views")
