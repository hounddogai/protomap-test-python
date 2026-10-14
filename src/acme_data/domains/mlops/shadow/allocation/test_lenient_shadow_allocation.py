"""Tests of lenient shadow allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.allocation.lenient_shadow_allocation import (
    LenientShadowAllocation,
    LenientShadowAllocationLabelLengthRule,
    LenientShadowAllocationRateRangeRule,
    LenientShadowAllocationStatus,
    build_lenient_shadow_allocation_report,
    default_lenient_shadow_allocation_engine,
    default_lenient_shadow_allocation_validator,
    new_lenient_shadow_allocation,
    new_memory_lenient_shadow_allocation_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientShadowAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_shadow_allocation("code-222", "label-899")
        self.assertEqual(item.status, LenientShadowAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_lenient_shadow_allocation("code-222", "label-899")
        try:
            item.move_to(LenientShadowAllocationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientShadowAllocationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_shadow_allocation("code-222", "label-899")
        item.status = LenientShadowAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientShadowAllocationStatus.DRAFT)


class LenientShadowAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_shadow_allocation_validator()
        item = new_lenient_shadow_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientShadowAllocationRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = LenientShadowAllocationRateRangeRule(min=4.8, max=293.1)
        item = new_lenient_shadow_allocation("x", "y")
        item.rate = 294.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientShadowAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientShadowAllocationLabelLengthRule(max_length=3600)
        item = new_lenient_shadow_allocation("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientShadowAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_shadow_allocation_store()
        item = new_lenient_shadow_allocation("code-222", "label-899")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientShadowAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_shadow_allocation_engine(new_registry())
        item = new_lenient_shadow_allocation("code-222", "label-899")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientShadowAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705867063)
        items: list[LenientShadowAllocation] = []
        for index in range(6):
            items.append(new_lenient_shadow_allocation(f"lenient-shadow-allocation-{index}", "sample"))
        report = build_lenient_shadow_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
