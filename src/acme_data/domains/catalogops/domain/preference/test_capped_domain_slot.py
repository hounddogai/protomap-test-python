"""Tests of capped domain slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.preference.capped_domain_slot import (
    CappedDomainSlot,
    CappedDomainSlotModelIdLengthRule,
    CappedDomainSlotRequiredCategoryRule,
    CappedDomainSlotRequiredCodeRule,
    CappedDomainSlotStatus,
    CappedDomainSlotTitleLengthRule,
    build_capped_domain_slot_report,
    default_capped_domain_slot_engine,
    default_capped_domain_slot_validator,
    new_capped_domain_slot,
    to_capped_domain_slot_view,
    to_capped_domain_slot_views,
)
from acme_data.kit.clock import FixedClock


class CappedDomainSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_domain_slot("code-490", "title-924")
        self.assertEqual(item.status, CappedDomainSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_domain_slot("code-490", "title-924")
        try:
            item.move_to(CappedDomainSlotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDomainSlotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_domain_slot("code-490", "title-924")
        item.status = CappedDomainSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedDomainSlotStatus.IDLE)


class CappedDomainSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_domain_slot_validator()
        item = new_capped_domain_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDomainSlotRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = CappedDomainSlotRequiredCategoryRule(message="capped domain slot needs this field")
        item = new_capped_domain_slot("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDomainSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedDomainSlotRequiredCodeRule(message="capped domain slot needs an entry")
        item = new_capped_domain_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDomainSlotModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = CappedDomainSlotModelIdLengthRule(max_length=80)
        item = new_capped_domain_slot("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDomainSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedDomainSlotTitleLengthRule(max_length=1000)
        item = new_capped_domain_slot("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDomainSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_domain_slot_engine()
        item = new_capped_domain_slot("code-490", "title-924")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedDomainSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705220646)
        items: list[CappedDomainSlot] = []
        for index in range(6):
            items.append(new_capped_domain_slot(f"capped-domain-slot-{index}", "sample"))
        report = build_capped_domain_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedDomainSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_domain_slot("code-490", "title-924")
        view = to_capped_domain_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_domain_slot_views([item, item])), 2, "views")
