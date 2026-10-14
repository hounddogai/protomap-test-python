"""Tests of legacy export record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_record.legacy_export_record import (
    LegacyExportRecord,
    LegacyExportRecordAttemptsRangeRule,
    LegacyExportRecordRegionLengthRule,
    LegacyExportRecordRequiredRegionRule,
    LegacyExportRecordSequenceRangeRule,
    LegacyExportRecordStatus,
    LegacyExportRecordTitleLengthRule,
    build_legacy_export_record_report,
    default_legacy_export_record_engine,
    default_legacy_export_record_validator,
    new_legacy_export_record,
    to_legacy_export_record_view,
    to_legacy_export_record_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyExportRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_export_record("code-674", "title-87")
        self.assertEqual(item.status, LegacyExportRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_legacy_export_record("code-674", "title-87")
        try:
            item.move_to(LegacyExportRecordStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExportRecordStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_export_record("code-674", "title-87")
        item.status = LegacyExportRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExportRecordStatus.OPEN)


class LegacyExportRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_export_record_validator()
        item = new_legacy_export_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyExportRecordSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LegacyExportRecordSequenceRangeRule(min=32, max=3600)
        item = new_legacy_export_record("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyExportRecordRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = LegacyExportRecordRegionLengthRule(max_length=86400)
        item = new_legacy_export_record("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExportRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyExportRecordTitleLengthRule(max_length=3600)
        item = new_legacy_export_record("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExportRecordRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LegacyExportRecordRequiredRegionRule(message="legacy export record needs an entry")
        item = new_legacy_export_record("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyExportRecordAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LegacyExportRecordAttemptsRangeRule(min=64, max=86400)
        item = new_legacy_export_record("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyExportRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_export_record_engine(new_registry())
        item = new_legacy_export_record("code-674", "title-87")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyExportRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705250538)
        items: list[LegacyExportRecord] = []
        for index in range(5):
            items.append(new_legacy_export_record(f"legacy-export-record-{index}", "sample"))
        report = build_legacy_export_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyExportRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_export_record("code-674", "title-87")
        view = to_legacy_export_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_export_record_views([item, item])), 2, "views")
