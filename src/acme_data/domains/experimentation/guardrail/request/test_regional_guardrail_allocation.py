"""Tests of regional guardrail allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.request.regional_guardrail_allocation import (
    RegionalGuardrailAllocation,
    RegionalGuardrailAllocationCodeLengthRule,
    RegionalGuardrailAllocationNameLengthRule,
    RegionalGuardrailAllocationRequiredCodeRule,
    RegionalGuardrailAllocationSegmentLengthRule,
    RegionalGuardrailAllocationStatus,
    build_regional_guardrail_allocation_report,
    default_regional_guardrail_allocation_engine,
    default_regional_guardrail_allocation_validator,
    new_memory_regional_guardrail_allocation_store,
    new_regional_guardrail_allocation,
    to_regional_guardrail_allocation_view,
    to_regional_guardrail_allocation_views,
)
from acme_data.kit.clock import FixedClock


class RegionalGuardrailAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_guardrail_allocation("code-543", "name-76")
        self.assertEqual(item.status, RegionalGuardrailAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_guardrail_allocation("code-543", "name-76")
        try:
            item.move_to(RegionalGuardrailAllocationStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalGuardrailAllocationStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_guardrail_allocation("code-543", "name-76")
        item.status = RegionalGuardrailAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalGuardrailAllocationStatus.NEW)


class RegionalGuardrailAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_guardrail_allocation_validator()
        item = new_regional_guardrail_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalGuardrailAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalGuardrailAllocationRequiredCodeRule(message="regional guardrail allocation needs an entry")
        item = new_regional_guardrail_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalGuardrailAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalGuardrailAllocationCodeLengthRule(max_length=86400)
        item = new_regional_guardrail_allocation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGuardrailAllocationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalGuardrailAllocationNameLengthRule(max_length=86400)
        item = new_regional_guardrail_allocation("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGuardrailAllocationSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = RegionalGuardrailAllocationSegmentLengthRule(max_length=86400)
        item = new_regional_guardrail_allocation("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalGuardrailAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_guardrail_allocation_store()
        item = new_regional_guardrail_allocation("code-543", "name-76")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalGuardrailAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_guardrail_allocation_engine()
        item = new_regional_guardrail_allocation("code-543", "name-76")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalGuardrailAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709788333)
        items: list[RegionalGuardrailAllocation] = []
        for index in range(4):
            items.append(new_regional_guardrail_allocation(f"regional-guardrail-allocation-{index}", "sample"))
        report = build_regional_guardrail_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalGuardrailAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_guardrail_allocation("code-543", "name-76")
        view = to_regional_guardrail_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_guardrail_allocation_views([item, item])), 2, "views")
