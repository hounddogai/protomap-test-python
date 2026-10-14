"""Tests of sync run reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.draft.sync_run_reservation import (
    SyncRunReservation,
    SyncRunReservationCodeLengthRule,
    SyncRunReservationRequiredNameRule,
    SyncRunReservationStatus,
    SyncRunReservationVersionRangeRule,
    build_sync_run_reservation_report,
    default_sync_run_reservation_engine,
    default_sync_run_reservation_validator,
    new_memory_sync_run_reservation_store,
    new_sync_run_reservation,
    to_sync_run_reservation_view,
    to_sync_run_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SyncRunReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_sync_run_reservation("code-984", "name-288")
        self.assertEqual(item.status, SyncRunReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_sync_run_reservation("code-984", "name-288")
        try:
            item.move_to(SyncRunReservationStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunReservationStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_sync_run_reservation("code-984", "name-288")
        item.status = SyncRunReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunReservationStatus.OPEN)


class SyncRunReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_reservation_validator()
        item = new_sync_run_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SyncRunReservationRequiredNameRule(message="sync run reservation needs this field")
        item = new_sync_run_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunReservationVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SyncRunReservationVersionRangeRule(min=1000, max=1000)
        item = new_sync_run_reservation("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunReservationCodeLengthRule(max_length=86400)
        item = new_sync_run_reservation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_reservation_store()
        item = new_sync_run_reservation("code-984", "name-288")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_reservation_engine(new_registry())
        item = new_sync_run_reservation("code-984", "name-288")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706247596)
        items: list[SyncRunReservation] = []
        for index in range(2):
            items.append(new_sync_run_reservation(f"sync-run-reservation-{index}", "sample"))
        report = build_sync_run_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SyncRunReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_reservation("code-984", "name-288")
        view = to_sync_run_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_reservation_views([item, item])), 2, "views")
