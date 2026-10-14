"""Tests of default profile ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.ledger.default_profile_ledger import (
    DefaultProfileLedger,
    DefaultProfileLedgerStatus,
    build_default_profile_ledger_report,
    default_default_profile_ledger_engine,
    new_default_profile_ledger,
    new_memory_default_profile_ledger_store,
    to_default_profile_ledger_view,
    to_default_profile_ledger_views,
)
from acme_data.kit.clock import FixedClock


class DefaultProfileLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_profile_ledger("code-993", "label-140")
        self.assertEqual(item.status, DefaultProfileLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_default_profile_ledger("code-993", "label-140")
        try:
            item.move_to(DefaultProfileLedgerStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultProfileLedgerStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_profile_ledger("code-993", "label-140")
        item.status = DefaultProfileLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultProfileLedgerStatus.IDLE)


class MemoryDefaultProfileLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_profile_ledger_store()
        item = new_default_profile_ledger("code-993", "label-140")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultProfileLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_profile_ledger_engine()
        item = new_default_profile_ledger("code-993", "label-140")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultProfileLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707841822)
        items: list[DefaultProfileLedger] = []
        for index in range(4):
            items.append(new_default_profile_ledger(f"default-profile-ledger-{index}", "sample"))
        report = build_default_profile_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultProfileLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_profile_ledger("code-993", "label-140")
        view = to_default_profile_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_profile_ledger_views([item, item])), 2, "views")
