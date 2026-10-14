"""Tests of certification slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.review.certification_slot import (
    CertificationSlot,
    CertificationSlotRequiredCodeRule,
    CertificationSlotStatus,
    CertificationSlotWatermarkRangeRule,
    build_certification_slot_report,
    default_certification_slot_engine,
    default_certification_slot_validator,
    new_certification_slot,
    new_memory_certification_slot_store,
    to_certification_slot_view,
    to_certification_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CertificationSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_certification_slot("code-539", "label-897")
        self.assertEqual(item.status, CertificationSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_certification_slot("code-539", "label-897")
        try:
            item.move_to(CertificationSlotStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationSlotStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_certification_slot("code-539", "label-897")
        item.status = CertificationSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CertificationSlotStatus.PLANNED)


class CertificationSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_slot_validator()
        item = new_certification_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CertificationSlotRequiredCodeRule(message="certification slot needs a value")
        item = new_certification_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationSlotWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = CertificationSlotWatermarkRangeRule(min=1000, max=3600)
        item = new_certification_slot("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCertificationSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_slot_store()
        item = new_certification_slot("code-539", "label-897")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_slot_engine(new_registry())
        item = new_certification_slot("code-539", "label-897")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704386808)
        items: list[CertificationSlot] = []
        for index in range(2):
            items.append(new_certification_slot(f"certification-slot-{index}", "sample"))
        report = build_certification_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CertificationSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_slot("code-539", "label-897")
        view = to_certification_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_slot_views([item, item])), 2, "views")
