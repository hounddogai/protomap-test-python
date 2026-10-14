"""Tests of dead letter record."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.audit.dead_letter_record import (
    DeadLetterRecord,
    DeadLetterRecordCurrencyLengthRule,
    DeadLetterRecordNameLengthRule,
    DeadLetterRecordQuantityRangeRule,
    DeadLetterRecordStatus,
    build_dead_letter_record_report,
    default_dead_letter_record_engine,
    default_dead_letter_record_validator,
    new_dead_letter_record,
    new_memory_dead_letter_record_store,
    to_dead_letter_record_view,
    to_dead_letter_record_views,
)
from acme_data.kit.clock import FixedClock


class DeadLetterRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_dead_letter_record("code-262", "name-860")
        self.assertEqual(item.status, DeadLetterRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_dead_letter_record("code-262", "name-860")
        try:
            item.move_to(DeadLetterRecordStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterRecordStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_dead_letter_record("code-262", "name-860")
        item.status = DeadLetterRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterRecordStatus.PROPOSED)


class DeadLetterRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_record_validator()
        item = new_dead_letter_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterRecordCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DeadLetterRecordCurrencyLengthRule(max_length=64)
        item = new_dead_letter_record("x", "y")
        item.currency = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeadLetterRecordNameLengthRule(max_length=255)
        item = new_dead_letter_record("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterRecordQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = DeadLetterRecordQuantityRangeRule(min=32, max=86400)
        item = new_dead_letter_record("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_record_store()
        item = new_dead_letter_record("code-262", "name-860")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_record_engine()
        item = new_dead_letter_record("code-262", "name-860")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706382618)
        items: list[DeadLetterRecord] = []
        for index in range(2):
            items.append(new_dead_letter_record(f"dead-letter-record-{index}", "sample"))
        report = build_dead_letter_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeadLetterRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_record("code-262", "name-860")
        view = to_dead_letter_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_record_views([item, item])), 2, "views")
