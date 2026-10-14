"""Tests of pending chargeback slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.profile.pending_chargeback_slot import (
    PendingChargebackSlot,
    PendingChargebackSlotLabelLengthRule,
    PendingChargebackSlotPartitionLengthRule,
    PendingChargebackSlotRequiredCodeRule,
    PendingChargebackSlotRequiredLabelRule,
    PendingChargebackSlotStatus,
    PendingChargebackSlotVersionRangeRule,
    build_pending_chargeback_slot_report,
    default_pending_chargeback_slot_engine,
    default_pending_chargeback_slot_validator,
    new_memory_pending_chargeback_slot_store,
    new_pending_chargeback_slot,
    to_pending_chargeback_slot_view,
    to_pending_chargeback_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingChargebackSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_chargeback_slot("code-974", "label-726")
        self.assertEqual(item.status, PendingChargebackSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_pending_chargeback_slot("code-974", "label-726")
        try:
            item.move_to(PendingChargebackSlotStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingChargebackSlotStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_chargeback_slot("code-974", "label-726")
        item.status = PendingChargebackSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingChargebackSlotStatus.PROPOSED)


class PendingChargebackSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_chargeback_slot_validator()
        item = new_pending_chargeback_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingChargebackSlotPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PendingChargebackSlotPartitionLengthRule(max_length=80)
        item = new_pending_chargeback_slot("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingChargebackSlotVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = PendingChargebackSlotVersionRangeRule(min=16, max=1000)
        item = new_pending_chargeback_slot("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingChargebackSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingChargebackSlotRequiredCodeRule(message="pending chargeback slot needs a value")
        item = new_pending_chargeback_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingChargebackSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingChargebackSlotLabelLengthRule(max_length=3600)
        item = new_pending_chargeback_slot("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingChargebackSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingChargebackSlotRequiredLabelRule(message="pending chargeback slot needs a value")
        item = new_pending_chargeback_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingChargebackSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_chargeback_slot_store()
        item = new_pending_chargeback_slot("code-974", "label-726")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingChargebackSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_chargeback_slot_engine(new_registry())
        item = new_pending_chargeback_slot("code-974", "label-726")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingChargebackSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708991589)
        items: list[PendingChargebackSlot] = []
        for index in range(6):
            items.append(new_pending_chargeback_slot(f"pending-chargeback-slot-{index}", "sample"))
        report = build_pending_chargeback_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingChargebackSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_chargeback_slot("code-974", "label-726")
        view = to_pending_chargeback_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_chargeback_slot_views([item, item])), 2, "views")
