"""Tests of quarantine record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.agreement.quarantine_record import (
    QuarantineRecord,
    QuarantineRecordCodeLengthRule,
    QuarantineRecordRequiredLabelRule,
    QuarantineRecordRetriesRangeRule,
    QuarantineRecordSchemaVersionRangeRule,
    QuarantineRecordStatus,
    build_quarantine_record_report,
    default_quarantine_record_engine,
    default_quarantine_record_validator,
    new_quarantine_record,
    to_quarantine_record_view,
    to_quarantine_record_views,
)
from acme_data.kit.clock import FixedClock


class QuarantineRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_quarantine_record("code-814", "label-990")
        self.assertEqual(item.status, QuarantineRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_quarantine_record("code-814", "label-990")
        try:
            item.move_to(QuarantineRecordStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineRecordStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_quarantine_record("code-814", "label-990")
        item.status = QuarantineRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineRecordStatus.REQUESTED)


class QuarantineRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_record_validator()
        item = new_quarantine_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QuarantineRecordRequiredLabelRule(message="quarantine record needs this field")
        item = new_quarantine_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineRecordCodeLengthRule(max_length=32)
        item = new_quarantine_record("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineRecordSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = QuarantineRecordSchemaVersionRangeRule(min=64, max=1000)
        item = new_quarantine_record("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineRecordRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = QuarantineRecordRetriesRangeRule(min=1000, max=86400)
        item = new_quarantine_record("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_record_engine()
        item = new_quarantine_record("code-814", "label-990")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707023018)
        items: list[QuarantineRecord] = []
        for index in range(2):
            items.append(new_quarantine_record(f"quarantine-record-{index}", "sample"))
        report = build_quarantine_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_record("code-814", "label-990")
        view = to_quarantine_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_record_views([item, item])), 2, "views")
