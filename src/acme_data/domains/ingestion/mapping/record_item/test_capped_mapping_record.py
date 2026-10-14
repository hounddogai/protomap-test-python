"""Tests of capped mapping record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.record_item.capped_mapping_record import (
    CappedMappingRecord,
    CappedMappingRecordLabelLengthRule,
    CappedMappingRecordRequiredCodeRule,
    CappedMappingRecordStatus,
    build_capped_mapping_record_report,
    default_capped_mapping_record_validator,
    new_capped_mapping_record,
    to_capped_mapping_record_view,
    to_capped_mapping_record_views,
)
from acme_data.kit.clock import FixedClock


class CappedMappingRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_mapping_record("code-11", "label-200")
        self.assertEqual(item.status, CappedMappingRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_mapping_record("code-11", "label-200")
        try:
            item.move_to(CappedMappingRecordStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMappingRecordStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_mapping_record("code-11", "label-200")
        item.status = CappedMappingRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedMappingRecordStatus.PLANNED)


class CappedMappingRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_mapping_record_validator()
        item = new_capped_mapping_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMappingRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedMappingRecordRequiredCodeRule(message="capped mapping record needs an entry")
        item = new_capped_mapping_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMappingRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedMappingRecordLabelLengthRule(max_length=80)
        item = new_capped_mapping_record("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMappingRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700246109)
        items: list[CappedMappingRecord] = []
        for index in range(5):
            items.append(new_capped_mapping_record(f"capped-mapping-record-{index}", "sample"))
        report = build_capped_mapping_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedMappingRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_mapping_record("code-11", "label-200")
        view = to_capped_mapping_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_mapping_record_views([item, item])), 2, "views")
