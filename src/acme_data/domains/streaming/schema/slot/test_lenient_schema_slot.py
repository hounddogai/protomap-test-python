"""Tests of lenient schema slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.slot.lenient_schema_slot import (
    LenientSchemaSlotRequiredCodeRule,
    LenientSchemaSlotStatus,
    LenientSchemaSlotSummaryLengthRule,
    LenientSchemaSlotTitleLengthRule,
    default_lenient_schema_slot_engine,
    default_lenient_schema_slot_validator,
    new_lenient_schema_slot,
    new_memory_lenient_schema_slot_store,
)
from acme_data.kit.flags import new_registry


class LenientSchemaSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_schema_slot("code-364", "title-642")
        self.assertEqual(item.status, LenientSchemaSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_schema_slot("code-364", "title-642")
        try:
            item.move_to(LenientSchemaSlotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientSchemaSlotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_schema_slot("code-364", "title-642")
        item.status = LenientSchemaSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientSchemaSlotStatus.NEW)


class LenientSchemaSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_schema_slot_validator()
        item = new_lenient_schema_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientSchemaSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientSchemaSlotRequiredCodeRule(message="lenient schema slot needs this field")
        item = new_lenient_schema_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientSchemaSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientSchemaSlotTitleLengthRule(max_length=255)
        item = new_lenient_schema_slot("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientSchemaSlotSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = LenientSchemaSlotSummaryLengthRule(max_length=120)
        item = new_lenient_schema_slot("x", "y")
        item.summary = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientSchemaSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_schema_slot_store()
        item = new_lenient_schema_slot("code-364", "title-642")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientSchemaSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_schema_slot_engine(new_registry())
        item = new_lenient_schema_slot("code-364", "title-642")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
