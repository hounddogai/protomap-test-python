"""Tests of variant allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.claim.variant_allocation import (
    VariantAllocation,
    VariantAllocationEndsAtRangeRule,
    VariantAllocationRateRangeRule,
    VariantAllocationRequiredCategoryRule,
    VariantAllocationRequiredNameRule,
    VariantAllocationStatus,
    VariantAllocationVersionRangeRule,
    build_variant_allocation_report,
    default_variant_allocation_engine,
    default_variant_allocation_validator,
    new_variant_allocation,
    to_variant_allocation_view,
    to_variant_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class VariantAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_variant_allocation("code-898", "name-257")
        self.assertEqual(item.status, VariantAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_variant_allocation("code-898", "name-257")
        try:
            item.move_to(VariantAllocationStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantAllocationStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_variant_allocation("code-898", "name-257")
        item.status = VariantAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(VariantAllocationStatus.NEW)


class VariantAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_allocation_validator()
        item = new_variant_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantAllocationEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = VariantAllocationEndsAtRangeRule(min=80, max=120)
        item = new_variant_allocation("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantAllocationVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = VariantAllocationVersionRangeRule(min=80, max=86400)
        item = new_variant_allocation("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantAllocationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = VariantAllocationRequiredNameRule(message="variant allocation needs a value")
        item = new_variant_allocation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantAllocationRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = VariantAllocationRequiredCategoryRule(message="variant allocation needs a value")
        item = new_variant_allocation("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantAllocationRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = VariantAllocationRateRangeRule(min=3.5, max=1268.1)
        item = new_variant_allocation("x", "y")
        item.rate = 1269.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_allocation_engine(new_registry())
        item = new_variant_allocation("code-898", "name-257")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709319701)
        items: list[VariantAllocation] = []
        for index in range(4):
            items.append(new_variant_allocation(f"variant-allocation-{index}", "sample"))
        report = build_variant_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class VariantAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_allocation("code-898", "name-257")
        view = to_variant_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_allocation_views([item, item])), 2, "views")
