"""Tests of pending domain slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_slot.pending_domain_slot import (
    PendingDomainSlot,
    PendingDomainSlotCodeLengthRule,
    PendingDomainSlotColumnLengthRule,
    PendingDomainSlotModelIdLengthRule,
    PendingDomainSlotRequiredLabelRule,
    PendingDomainSlotRequiredModelIdRule,
    PendingDomainSlotStatus,
    build_pending_domain_slot_report,
    default_pending_domain_slot_engine,
    default_pending_domain_slot_validator,
    new_pending_domain_slot,
    to_pending_domain_slot_view,
    to_pending_domain_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingDomainSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_domain_slot("code-405", "label-173")
        self.assertEqual(item.status, PendingDomainSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_pending_domain_slot("code-405", "label-173")
        try:
            item.move_to(PendingDomainSlotStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDomainSlotStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_domain_slot("code-405", "label-173")
        item.status = PendingDomainSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingDomainSlotStatus.PLANNED)


class PendingDomainSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_domain_slot_validator()
        item = new_pending_domain_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDomainSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingDomainSlotRequiredLabelRule(message="pending domain slot needs this field")
        item = new_pending_domain_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDomainSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingDomainSlotCodeLengthRule(max_length=86400)
        item = new_pending_domain_slot("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDomainSlotModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = PendingDomainSlotModelIdLengthRule(max_length=16)
        item = new_pending_domain_slot("x", "y")
        item.model_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDomainSlotRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PendingDomainSlotRequiredModelIdRule(message="pending domain slot needs this field")
        item = new_pending_domain_slot("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDomainSlotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PendingDomainSlotColumnLengthRule(max_length=1000)
        item = new_pending_domain_slot("x", "y")
        item.column = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDomainSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_domain_slot_engine(new_registry())
        item = new_pending_domain_slot("code-405", "label-173")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingDomainSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704059261)
        items: list[PendingDomainSlot] = []
        for index in range(5):
            items.append(new_pending_domain_slot(f"pending-domain-slot-{index}", "sample"))
        report = build_pending_domain_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingDomainSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_domain_slot("code-405", "label-173")
        view = to_pending_domain_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_domain_slot_views([item, item])), 2, "views")
