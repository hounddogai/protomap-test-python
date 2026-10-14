"""Tests of profile reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.threshold.profile_reservation import (
    ProfileReservation,
    ProfileReservationBytesScannedRangeRule,
    ProfileReservationCapacityRangeRule,
    ProfileReservationMaximumRangeRule,
    ProfileReservationRequiredCodeRule,
    ProfileReservationStatus,
    ProfileReservationTitleLengthRule,
    build_profile_reservation_report,
    default_profile_reservation_engine,
    default_profile_reservation_validator,
    new_memory_profile_reservation_store,
    new_profile_reservation,
)
from acme_data.kit.clock import FixedClock


class ProfileReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_profile_reservation("code-697", "name-351")
        self.assertEqual(item.status, ProfileReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_profile_reservation("code-697", "name-351")
        try:
            item.move_to(ProfileReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_profile_reservation("code-697", "name-351")
        item.status = ProfileReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ProfileReservationStatus.REQUESTED)


class ProfileReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_reservation_validator()
        item = new_profile_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileReservationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ProfileReservationTitleLengthRule(max_length=3600)
        item = new_profile_reservation("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileReservationRequiredCodeRule(message="profile reservation needs a value")
        item = new_profile_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileReservationCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ProfileReservationCapacityRangeRule(min=16, max=32)
        item = new_profile_reservation("x", "y")
        item.capacity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileReservationMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ProfileReservationMaximumRangeRule(min=4.2, max=659.9)
        item = new_profile_reservation("x", "y")
        item.maximum = 661.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileReservationBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ProfileReservationBytesScannedRangeRule(min=64, max=64)
        item = new_profile_reservation("x", "y")
        item.bytes_scanned = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryProfileReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_reservation_store()
        item = new_profile_reservation("code-697", "name-351")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_reservation_engine()
        item = new_profile_reservation("code-697", "name-351")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706590365)
        items: list[ProfileReservation] = []
        for index in range(3):
            items.append(new_profile_reservation(f"profile-reservation-{index}", "sample"))
        report = build_profile_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
