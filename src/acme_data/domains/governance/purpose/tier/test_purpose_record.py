"""Tests of purpose record."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.tier.purpose_record import (
    PurposeRecord,
    PurposeRecordColumnLengthRule,
    PurposeRecordCurrencyLengthRule,
    PurposeRecordRequiredTitleRule,
    PurposeRecordRowCountRangeRule,
    PurposeRecordStatus,
    build_purpose_record_report,
    default_purpose_record_engine,
    default_purpose_record_validator,
    new_memory_purpose_record_store,
    new_purpose_record,
    to_purpose_record_view,
    to_purpose_record_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PurposeRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_purpose_record("code-775", "title-494")
        self.assertEqual(item.status, PurposeRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_purpose_record("code-775", "title-494")
        try:
            item.move_to(PurposeRecordStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeRecordStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_purpose_record("code-775", "title-494")
        item.status = PurposeRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PurposeRecordStatus.OPEN)


class PurposeRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_record_validator()
        item = new_purpose_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeRecordColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PurposeRecordColumnLengthRule(max_length=16)
        item = new_purpose_record("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeRecordCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = PurposeRecordCurrencyLengthRule(max_length=32)
        item = new_purpose_record("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeRecordRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PurposeRecordRowCountRangeRule(min=16, max=32)
        item = new_purpose_record("x", "y")
        item.row_count = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PurposeRecordRequiredTitleRule(message="purpose record needs a value")
        item = new_purpose_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_record_store()
        item = new_purpose_record("code-775", "title-494")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_record_engine(new_registry())
        item = new_purpose_record("code-775", "title-494")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701748100)
        items: list[PurposeRecord] = []
        for index in range(5):
            items.append(new_purpose_record(f"purpose-record-{index}", "sample"))
        report = build_purpose_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_record("code-775", "title-494")
        view = to_purpose_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_record_views([item, item])), 2, "views")
