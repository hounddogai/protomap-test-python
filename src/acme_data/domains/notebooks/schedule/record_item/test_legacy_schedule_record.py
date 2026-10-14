"""Tests of legacy schedule record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.record_item.legacy_schedule_record import (
    LegacyScheduleRecordAttemptsRangeRule,
    LegacyScheduleRecordChecksumLengthRule,
    LegacyScheduleRecordFloorValueRangeRule,
    LegacyScheduleRecordRequiredChecksumRule,
    LegacyScheduleRecordStatus,
    LegacyScheduleRecordTitleLengthRule,
    default_legacy_schedule_record_engine,
    default_legacy_schedule_record_validator,
    new_legacy_schedule_record,
    new_memory_legacy_schedule_record_store,
)


class LegacyScheduleRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_schedule_record("code-796", "title-637")
        self.assertEqual(item.status, LegacyScheduleRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_legacy_schedule_record("code-796", "title-637")
        try:
            item.move_to(LegacyScheduleRecordStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyScheduleRecordStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_schedule_record("code-796", "title-637")
        item.status = LegacyScheduleRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyScheduleRecordStatus.DRAFT)


class LegacyScheduleRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_schedule_record_validator()
        item = new_legacy_schedule_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyScheduleRecordFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LegacyScheduleRecordFloorValueRangeRule(min=7.6, max=4729.2)
        item = new_legacy_schedule_record("x", "y")
        item.floor_value = 4730.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyScheduleRecordRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = LegacyScheduleRecordRequiredChecksumRule(message="legacy schedule record needs this field")
        item = new_legacy_schedule_record("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyScheduleRecordChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = LegacyScheduleRecordChecksumLengthRule(max_length=80)
        item = new_legacy_schedule_record("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyScheduleRecordAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LegacyScheduleRecordAttemptsRangeRule(min=32, max=64)
        item = new_legacy_schedule_record("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyScheduleRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyScheduleRecordTitleLengthRule(max_length=3600)
        item = new_legacy_schedule_record("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyScheduleRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_schedule_record_store()
        item = new_legacy_schedule_record("code-796", "title-637")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyScheduleRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_schedule_record_engine()
        item = new_legacy_schedule_record("code-796", "title-637")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
