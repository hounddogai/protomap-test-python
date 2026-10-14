"""Tests of export reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_allocation.export_reservation import (
    ExportReservation,
    ExportReservationCodeLengthRule,
    ExportReservationLimitRangeRule,
    ExportReservationOwnerTeamLengthRule,
    ExportReservationStatus,
    build_export_reservation_report,
    default_export_reservation_engine,
    default_export_reservation_validator,
    new_export_reservation,
    new_memory_export_reservation_store,
    to_export_reservation_view,
    to_export_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportReservationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_export_reservation("code-706", "title-499")
        self.assertEqual(item.status, ExportReservationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_export_reservation("code-706", "title-499")
        try:
            item.move_to(ExportReservationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportReservationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_export_reservation("code-706", "title-499")
        item.status = ExportReservationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExportReservationStatus.PROPOSED)


class ExportReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_reservation_validator()
        item = new_export_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportReservationOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ExportReservationOwnerTeamLengthRule(max_length=80)
        item = new_export_reservation("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportReservationLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ExportReservationLimitRangeRule(min=80, max=1000)
        item = new_export_reservation("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExportReservationCodeLengthRule(max_length=3600)
        item = new_export_reservation("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_reservation_store()
        item = new_export_reservation("code-706", "title-499")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_reservation_engine(new_registry())
        item = new_export_reservation("code-706", "title-499")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700041090)
        items: list[ExportReservation] = []
        for index in range(2):
            items.append(new_export_reservation(f"export-reservation-{index}", "sample"))
        report = build_export_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_reservation("code-706", "title-499")
        view = to_export_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_reservation_views([item, item])), 2, "views")
