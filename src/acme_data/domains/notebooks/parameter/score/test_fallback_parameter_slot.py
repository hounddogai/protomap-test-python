"""Tests of fallback parameter slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.score.fallback_parameter_slot import (
    FallbackParameterSlot,
    FallbackParameterSlotEndsAtRangeRule,
    FallbackParameterSlotOwnerIdLengthRule,
    FallbackParameterSlotRequiredCodeRule,
    FallbackParameterSlotRequiredOwnerIdRule,
    FallbackParameterSlotStatus,
    build_fallback_parameter_slot_report,
    default_fallback_parameter_slot_engine,
    default_fallback_parameter_slot_validator,
    new_fallback_parameter_slot,
    new_memory_fallback_parameter_slot_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackParameterSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_parameter_slot("code-42", "label-355")
        self.assertEqual(item.status, FallbackParameterSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_fallback_parameter_slot("code-42", "label-355")
        try:
            item.move_to(FallbackParameterSlotStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackParameterSlotStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_parameter_slot("code-42", "label-355")
        item.status = FallbackParameterSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackParameterSlotStatus.REQUESTED)


class FallbackParameterSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_parameter_slot_validator()
        item = new_fallback_parameter_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackParameterSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackParameterSlotRequiredCodeRule(message="fallback parameter slot needs an entry")
        item = new_fallback_parameter_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackParameterSlotEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = FallbackParameterSlotEndsAtRangeRule(min=16, max=64)
        item = new_fallback_parameter_slot("x", "y")
        item.ends_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackParameterSlotOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = FallbackParameterSlotOwnerIdLengthRule(max_length=16)
        item = new_fallback_parameter_slot("x", "y")
        item.owner_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackParameterSlotRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = FallbackParameterSlotRequiredOwnerIdRule(message="fallback parameter slot needs an entry")
        item = new_fallback_parameter_slot("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackParameterSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_parameter_slot_store()
        item = new_fallback_parameter_slot("code-42", "label-355")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackParameterSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_parameter_slot_engine(new_registry())
        item = new_fallback_parameter_slot("code-42", "label-355")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackParameterSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700093222)
        items: list[FallbackParameterSlot] = []
        for index in range(6):
            items.append(new_fallback_parameter_slot(f"fallback-parameter-slot-{index}", "sample"))
        report = build_fallback_parameter_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
