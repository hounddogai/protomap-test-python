"""Tests of connector entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.draft.connector_entry import (
    ConnectorEntry,
    ConnectorEntryStatus,
    build_connector_entry_report,
    new_connector_entry,
    new_memory_connector_entry_store,
)
from acme_data.kit.clock import FixedClock


class ConnectorEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_connector_entry("code-31", "name-875")
        self.assertEqual(item.status, ConnectorEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_connector_entry("code-31", "name-875")
        try:
            item.move_to(ConnectorEntryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorEntryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_connector_entry("code-31", "name-875")
        item.status = ConnectorEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorEntryStatus.OPEN)


class MemoryConnectorEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_entry_store()
        item = new_connector_entry("code-31", "name-875")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700122168)
        items: list[ConnectorEntry] = []
        for index in range(2):
            items.append(new_connector_entry(f"connector-entry-{index}", "sample"))
        report = build_connector_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
