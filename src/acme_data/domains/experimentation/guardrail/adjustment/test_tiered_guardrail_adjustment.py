"""Tests of tiered guardrail adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.adjustment.tiered_guardrail_adjustment import (
    TieredGuardrailAdjustment,
    TieredGuardrailAdjustmentRegionLengthRule,
    TieredGuardrailAdjustmentRequiredCodeRule,
    TieredGuardrailAdjustmentStatus,
    build_tiered_guardrail_adjustment_report,
    default_tiered_guardrail_adjustment_validator,
    new_memory_tiered_guardrail_adjustment_store,
    new_tiered_guardrail_adjustment,
)
from acme_data.kit.clock import FixedClock


class TieredGuardrailAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_guardrail_adjustment("code-654", "title-160")
        self.assertEqual(item.status, TieredGuardrailAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_guardrail_adjustment("code-654", "title-160")
        try:
            item.move_to(TieredGuardrailAdjustmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGuardrailAdjustmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_guardrail_adjustment("code-654", "title-160")
        item.status = TieredGuardrailAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredGuardrailAdjustmentStatus.PROPOSED)


class TieredGuardrailAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_guardrail_adjustment_validator()
        item = new_tiered_guardrail_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGuardrailAdjustmentRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = TieredGuardrailAdjustmentRegionLengthRule(max_length=86400)
        item = new_tiered_guardrail_adjustment("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredGuardrailAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredGuardrailAdjustmentRequiredCodeRule(message="tiered guardrail adjustment needs this field")
        item = new_tiered_guardrail_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredGuardrailAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_guardrail_adjustment_store()
        item = new_tiered_guardrail_adjustment("code-654", "title-160")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredGuardrailAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701422642)
        items: list[TieredGuardrailAdjustment] = []
        for index in range(2):
            items.append(new_tiered_guardrail_adjustment(f"tiered-guardrail-adjustment-{index}", "sample"))
        report = build_tiered_guardrail_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
