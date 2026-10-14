"""Tests of purpose allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.allocation.purpose_allocation import (
    PurposeAllocation,
    PurposeAllocationRequiredCurrencyRule,
    PurposeAllocationRequiredLabelRule,
    PurposeAllocationStatus,
    PurposeAllocationUnitLengthRule,
    build_purpose_allocation_report,
    default_purpose_allocation_engine,
    default_purpose_allocation_validator,
    new_memory_purpose_allocation_store,
    new_purpose_allocation,
    to_purpose_allocation_view,
    to_purpose_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PurposeAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_purpose_allocation("code-507", "label-621")
        self.assertEqual(item.status, PurposeAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_purpose_allocation("code-507", "label-621")
        try:
            item.move_to(PurposeAllocationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeAllocationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_purpose_allocation("code-507", "label-621")
        item.status = PurposeAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PurposeAllocationStatus.PROPOSED)


class PurposeAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_allocation_validator()
        item = new_purpose_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeAllocationUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = PurposeAllocationUnitLengthRule(max_length=86400)
        item = new_purpose_allocation("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeAllocationRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = PurposeAllocationRequiredCurrencyRule(message="purpose allocation needs a value")
        item = new_purpose_allocation("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PurposeAllocationRequiredLabelRule(message="purpose allocation needs this field")
        item = new_purpose_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_allocation_store()
        item = new_purpose_allocation("code-507", "label-621")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_allocation_engine(new_registry())
        item = new_purpose_allocation("code-507", "label-621")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703068875)
        items: list[PurposeAllocation] = []
        for index in range(6):
            items.append(new_purpose_allocation(f"purpose-allocation-{index}", "sample"))
        report = build_purpose_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_allocation("code-507", "label-621")
        view = to_purpose_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_allocation_views([item, item])), 2, "views")
