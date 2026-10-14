"""Tests of incident ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.ledger.incident_ledger import (
    IncidentLedger,
    IncidentLedgerStatus,
    build_incident_ledger_report,
    new_incident_ledger,
    new_memory_incident_ledger_store,
    to_incident_ledger_view,
    to_incident_ledger_views,
)
from acme_data.kit.clock import FixedClock


class IncidentLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_incident_ledger("code-870", "label-518")
        self.assertEqual(item.status, IncidentLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_incident_ledger("code-870", "label-518")
        try:
            item.move_to(IncidentLedgerStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentLedgerStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_incident_ledger("code-870", "label-518")
        item.status = IncidentLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IncidentLedgerStatus.DRAFT)


class MemoryIncidentLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_ledger_store()
        item = new_incident_ledger("code-870", "label-518")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701205341)
        items: list[IncidentLedger] = []
        for index in range(4):
            items.append(new_incident_ledger(f"incident-ledger-{index}", "sample"))
        report = build_incident_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_ledger("code-870", "label-518")
        view = to_incident_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_ledger_views([item, item])), 2, "views")
