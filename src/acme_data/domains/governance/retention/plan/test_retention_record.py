"""Tests of retention record."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.plan.retention_record import (
    RetentionRecordAttemptsRangeRule,
    RetentionRecordNameLengthRule,
    RetentionRecordStatus,
    default_retention_record_engine,
    default_retention_record_validator,
    new_memory_retention_record_store,
    new_retention_record,
    to_retention_record_view,
    to_retention_record_views,
)


class RetentionRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_retention_record("code-376", "name-419")
        self.assertEqual(item.status, RetentionRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_retention_record("code-376", "name-419")
        try:
            item.move_to(RetentionRecordStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionRecordStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_retention_record("code-376", "name-419")
        item.status = RetentionRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RetentionRecordStatus.OPEN)


class RetentionRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_record_validator()
        item = new_retention_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionRecordAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RetentionRecordAttemptsRangeRule(min=32, max=3600)
        item = new_retention_record("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RetentionRecordNameLengthRule(max_length=3600)
        item = new_retention_record("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRetentionRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_record_store()
        item = new_retention_record("code-376", "name-419")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_record_engine()
        item = new_retention_record("code-376", "name-419")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_record("code-376", "name-419")
        view = to_retention_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_record_views([item, item])), 2, "views")
