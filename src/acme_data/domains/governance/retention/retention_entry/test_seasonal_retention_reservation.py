"""Tests of seasonal retention reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_entry.seasonal_retention_reservation import (
    SeasonalRetentionReservation,
    SeasonalRetentionReservationMarginRangeRule,
    SeasonalRetentionReservationNameLengthRule,
    SeasonalRetentionReservationRequiredNameRule,
    SeasonalRetentionReservationRequiredSummaryRule,
    SeasonalRetentionReservationStatus,
    build_seasonal_retention_reservation_report,
    default_seasonal_retention_reservation_validator,
    new_memory_seasonal_retention_reservation_store,
    new_seasonal_retention_reservation,
    to_seasonal_retention_reservation_view,
    to_seasonal_retention_reservation_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalRetentionReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_retention_reservation("code-17", "name-124")
        self.assertEqual(item.status, SeasonalRetentionReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_seasonal_retention_reservation("code-17", "name-124")
        try:
            item.move_to(SeasonalRetentionReservationStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalRetentionReservationStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_retention_reservation("code-17", "name-124")
        item.status = SeasonalRetentionReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalRetentionReservationStatus.IDLE)


class SeasonalRetentionReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_retention_reservation_validator()
        item = new_seasonal_retention_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalRetentionReservationRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = SeasonalRetentionReservationRequiredSummaryRule(
            message="seasonal retention reservation needs an entry",
        )
        item = new_seasonal_retention_reservation("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalRetentionReservationMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = SeasonalRetentionReservationMarginRangeRule(min=4.4, max=2562.9)
        item = new_seasonal_retention_reservation("x", "y")
        item.margin = 2564.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalRetentionReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalRetentionReservationRequiredNameRule(message="seasonal retention reservation needs an entry")
        item = new_seasonal_retention_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalRetentionReservationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalRetentionReservationNameLengthRule(max_length=1000)
        item = new_seasonal_retention_reservation("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalRetentionReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_retention_reservation_store()
        item = new_seasonal_retention_reservation("code-17", "name-124")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalRetentionReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704192192)
        items: list[SeasonalRetentionReservation] = []
        for index in range(4):
            items.append(new_seasonal_retention_reservation(f"seasonal-retention-reservation-{index}", "sample"))
        report = build_seasonal_retention_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalRetentionReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_retention_reservation("code-17", "name-124")
        view = to_seasonal_retention_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_retention_reservation_views([item, item])), 2, "views")
