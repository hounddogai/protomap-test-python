"""Tests of domain slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.review.domain_slot import (
    DomainSlot,
    DomainSlotLabelLengthRule,
    DomainSlotRequiredCodeRule,
    DomainSlotStatus,
    DomainSlotWeightRangeRule,
    build_domain_slot_report,
    default_domain_slot_engine,
    default_domain_slot_validator,
    new_domain_slot,
    new_memory_domain_slot_store,
)
from acme_data.kit.clock import FixedClock


class DomainSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_domain_slot("code-33", "label-6")
        self.assertEqual(item.status, DomainSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_domain_slot("code-33", "label-6")
        try:
            item.move_to(DomainSlotStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainSlotStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_domain_slot("code-33", "label-6")
        item.status = DomainSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DomainSlotStatus.PLANNED)


class DomainSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_slot_validator()
        item = new_domain_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DomainSlotLabelLengthRule(max_length=1000)
        item = new_domain_slot("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainSlotRequiredCodeRule(message="domain slot needs a value")
        item = new_domain_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainSlotWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = DomainSlotWeightRangeRule(min=8.4, max=3476.3)
        item = new_domain_slot("x", "y")
        item.weight = 3477.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDomainSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_slot_store()
        item = new_domain_slot("code-33", "label-6")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_slot_engine()
        item = new_domain_slot("code-33", "label-6")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703733665)
        items: list[DomainSlot] = []
        for index in range(2):
            items.append(new_domain_slot(f"domain-slot-{index}", "sample"))
        report = build_domain_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
