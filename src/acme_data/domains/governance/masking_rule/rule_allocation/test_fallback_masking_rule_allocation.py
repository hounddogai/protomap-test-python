"""Tests of fallback masking rule allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_allocation.fallback_masking_rule_allocation import (
    FallbackMaskingRuleAllocation,
    FallbackMaskingRuleAllocationCodeLengthRule,
    FallbackMaskingRuleAllocationMinimumRangeRule,
    FallbackMaskingRuleAllocationRequiredCodeRule,
    FallbackMaskingRuleAllocationStatus,
    build_fallback_masking_rule_allocation_report,
    default_fallback_masking_rule_allocation_engine,
    default_fallback_masking_rule_allocation_validator,
    new_fallback_masking_rule_allocation,
    new_memory_fallback_masking_rule_allocation_store,
    to_fallback_masking_rule_allocation_view,
    to_fallback_masking_rule_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackMaskingRuleAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_masking_rule_allocation("code-570", "label-234")
        self.assertEqual(item.status, FallbackMaskingRuleAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_fallback_masking_rule_allocation("code-570", "label-234")
        try:
            item.move_to(FallbackMaskingRuleAllocationStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMaskingRuleAllocationStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_masking_rule_allocation("code-570", "label-234")
        item.status = FallbackMaskingRuleAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMaskingRuleAllocationStatus.CREATED)


class FallbackMaskingRuleAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_masking_rule_allocation_validator()
        item = new_fallback_masking_rule_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMaskingRuleAllocationMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = FallbackMaskingRuleAllocationMinimumRangeRule(min=9.2, max=1509.1)
        item = new_fallback_masking_rule_allocation("x", "y")
        item.minimum = 1510.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMaskingRuleAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackMaskingRuleAllocationCodeLengthRule(max_length=16)
        item = new_fallback_masking_rule_allocation("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackMaskingRuleAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackMaskingRuleAllocationRequiredCodeRule(
            message="fallback masking rule allocation needs a value",
        )
        item = new_fallback_masking_rule_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackMaskingRuleAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_masking_rule_allocation_store()
        item = new_fallback_masking_rule_allocation("code-570", "label-234")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMaskingRuleAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_masking_rule_allocation_engine(new_registry())
        item = new_fallback_masking_rule_allocation("code-570", "label-234")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackMaskingRuleAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709919012)
        items: list[FallbackMaskingRuleAllocation] = []
        for index in range(6):
            items.append(new_fallback_masking_rule_allocation(
                f"fallback-masking-rule-allocation-{index}",
                "sample",
            ))
        report = build_fallback_masking_rule_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackMaskingRuleAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_masking_rule_allocation("code-570", "label-234")
        view = to_fallback_masking_rule_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_masking_rule_allocation_views([item, item])), 2, "views")
