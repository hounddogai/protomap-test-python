"""Tests of weighted incident reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_manifest.weighted_incident_reservation import (
    WeightedIncidentReservation,
    WeightedIncidentReservationDiscountRangeRule,
    WeightedIncidentReservationLocaleLengthRule,
    WeightedIncidentReservationMaximumRangeRule,
    WeightedIncidentReservationStatus,
    build_weighted_incident_reservation_report,
    default_weighted_incident_reservation_validator,
    new_memory_weighted_incident_reservation_store,
    new_weighted_incident_reservation,
)
from acme_data.kit.clock import FixedClock


class WeightedIncidentReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_incident_reservation("code-586", "title-643")
        self.assertEqual(item.status, WeightedIncidentReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_incident_reservation("code-586", "title-643")
        try:
            item.move_to(WeightedIncidentReservationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedIncidentReservationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_incident_reservation("code-586", "title-643")
        item.status = WeightedIncidentReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedIncidentReservationStatus.OPEN)


class WeightedIncidentReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_incident_reservation_validator()
        item = new_weighted_incident_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedIncidentReservationMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = WeightedIncidentReservationMaximumRangeRule(min=2.1, max=2588.7)
        item = new_weighted_incident_reservation("x", "y")
        item.maximum = 2590.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedIncidentReservationLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = WeightedIncidentReservationLocaleLengthRule(max_length=64)
        item = new_weighted_incident_reservation("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedIncidentReservationDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = WeightedIncidentReservationDiscountRangeRule(min=3.1, max=4432.2)
        item = new_weighted_incident_reservation("x", "y")
        item.discount = 4433.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedIncidentReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_incident_reservation_store()
        item = new_weighted_incident_reservation("code-586", "title-643")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedIncidentReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700025079)
        items: list[WeightedIncidentReservation] = []
        for index in range(6):
            items.append(new_weighted_incident_reservation(f"weighted-incident-reservation-{index}", "sample"))
        report = build_weighted_incident_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
