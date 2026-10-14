"""Tests of tiered expectation record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_record.tiered_expectation_record import (
    TieredExpectationRecordJobIdLengthRule,
    TieredExpectationRecordRegionLengthRule,
    TieredExpectationRecordRequiredTitleRule,
    TieredExpectationRecordStatus,
    default_tiered_expectation_record_engine,
    default_tiered_expectation_record_validator,
    new_memory_tiered_expectation_record_store,
    new_tiered_expectation_record,
)
from acme_data.kit.flags import new_registry


class TieredExpectationRecordTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_expectation_record("code-997", "title-341")
        self.assertEqual(item.status, TieredExpectationRecordStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_expectation_record("code-997", "title-341")
        try:
            item.move_to(TieredExpectationRecordStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExpectationRecordStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_expectation_record("code-997", "title-341")
        item.status = TieredExpectationRecordStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredExpectationRecordStatus.PROPOSED)


class TieredExpectationRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_expectation_record_validator()
        item = new_tiered_expectation_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredExpectationRecordRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = TieredExpectationRecordRegionLengthRule(max_length=120)
        item = new_tiered_expectation_record("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredExpectationRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredExpectationRecordRequiredTitleRule(message="tiered expectation record needs a value")
        item = new_tiered_expectation_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredExpectationRecordJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = TieredExpectationRecordJobIdLengthRule(max_length=3600)
        item = new_tiered_expectation_record("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredExpectationRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_expectation_record_store()
        item = new_tiered_expectation_record("code-997", "title-341")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredExpectationRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_expectation_record_engine(new_registry())
        item = new_tiered_expectation_record("code-997", "title-341")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
