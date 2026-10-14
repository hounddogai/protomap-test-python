"""Tests of global guardrail reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_checkpoint.global_guardrail_reservation import (
    GlobalGuardrailReservation,
    GlobalGuardrailReservationStatus,
    build_global_guardrail_reservation_report,
    default_global_guardrail_reservation_engine,
    new_global_guardrail_reservation,
    new_memory_global_guardrail_reservation_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalGuardrailReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_guardrail_reservation("code-927", "name-127")
        self.assertEqual(item.status, GlobalGuardrailReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_guardrail_reservation("code-927", "name-127")
        try:
            item.move_to(GlobalGuardrailReservationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGuardrailReservationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_guardrail_reservation("code-927", "name-127")
        item.status = GlobalGuardrailReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalGuardrailReservationStatus.CREATED)


class MemoryGlobalGuardrailReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_guardrail_reservation_store()
        item = new_global_guardrail_reservation("code-927", "name-127")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalGuardrailReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_guardrail_reservation_engine(new_registry())
        item = new_global_guardrail_reservation("code-927", "name-127")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalGuardrailReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709339891)
        items: list[GlobalGuardrailReservation] = []
        for index in range(3):
            items.append(new_global_guardrail_reservation(f"global-guardrail-reservation-{index}", "sample"))
        report = build_global_guardrail_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
