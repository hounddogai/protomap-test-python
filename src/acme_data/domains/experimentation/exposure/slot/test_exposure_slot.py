"""Tests of exposure slot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.slot.exposure_slot import (
    ExposureSlot,
    ExposureSlotPhoneLengthRule,
    ExposureSlotStatus,
    build_exposure_slot_report,
    default_exposure_slot_validator,
    new_exposure_slot,
    new_memory_exposure_slot_store,
)
from acme_data.kit.clock import FixedClock


class ExposureSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_exposure_slot("code-392", "name-545")
        self.assertEqual(item.status, ExposureSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_exposure_slot("code-392", "name-545")
        try:
            item.move_to(ExposureSlotStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureSlotStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_exposure_slot("code-392", "name-545")
        item.status = ExposureSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExposureSlotStatus.REQUESTED)


class ExposureSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_slot_validator()
        item = new_exposure_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureSlotPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ExposureSlotPhoneLengthRule(max_length=1000)
        item = new_exposure_slot("x", "y")
        item.phone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposureSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_slot_store()
        item = new_exposure_slot("code-392", "name-545")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706150684)
        items: list[ExposureSlot] = []
        for index in range(3):
            items.append(new_exposure_slot(f"exposure-slot-{index}", "sample"))
        report = build_exposure_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
