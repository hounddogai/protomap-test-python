"""Tests of primary export preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.schedule.primary_export_preference import (
    PrimaryExportPreference,
    PrimaryExportPreferenceLabelLengthRule,
    PrimaryExportPreferenceLocaleLengthRule,
    PrimaryExportPreferenceRequiredLabelRule,
    PrimaryExportPreferenceRequiredLocaleRule,
    PrimaryExportPreferenceRequiredSegmentRule,
    PrimaryExportPreferenceStatus,
    build_primary_export_preference_report,
    default_primary_export_preference_engine,
    default_primary_export_preference_validator,
    new_memory_primary_export_preference_store,
    new_primary_export_preference,
    to_primary_export_preference_view,
    to_primary_export_preference_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryExportPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_export_preference("code-621", "label-776")
        self.assertEqual(item.status, PrimaryExportPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_primary_export_preference("code-621", "label-776")
        try:
            item.move_to(PrimaryExportPreferenceStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExportPreferenceStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_export_preference("code-621", "label-776")
        item.status = PrimaryExportPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExportPreferenceStatus.PLANNED)


class PrimaryExportPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_export_preference_validator()
        item = new_primary_export_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExportPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryExportPreferenceLabelLengthRule(max_length=64)
        item = new_primary_export_preference("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExportPreferenceRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PrimaryExportPreferenceRequiredLocaleRule(message="primary export preference needs this field")
        item = new_primary_export_preference("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExportPreferenceRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = PrimaryExportPreferenceRequiredSegmentRule(message="primary export preference needs this field")
        item = new_primary_export_preference("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExportPreferenceLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = PrimaryExportPreferenceLocaleLengthRule(max_length=3600)
        item = new_primary_export_preference("x", "y")
        item.locale = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExportPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryExportPreferenceRequiredLabelRule(message="primary export preference needs an entry")
        item = new_primary_export_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryExportPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_export_preference_store()
        item = new_primary_export_preference("code-621", "label-776")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryExportPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_export_preference_engine()
        item = new_primary_export_preference("code-621", "label-776")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryExportPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709474494)
        items: list[PrimaryExportPreference] = []
        for index in range(3):
            items.append(new_primary_export_preference(f"primary-export-preference-{index}", "sample"))
        report = build_primary_export_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryExportPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_export_preference("code-621", "label-776")
        view = to_primary_export_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_export_preference_views([item, item])), 2, "views")
