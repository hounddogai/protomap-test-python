"""Tests of connector variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.audit.connector_variance import (
    ConnectorVarianceStatus,
    new_connector_variance,
    new_memory_connector_variance_store,
)


class ConnectorVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_connector_variance("code-547", "label-69")
        self.assertEqual(item.status, ConnectorVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_connector_variance("code-547", "label-69")
        try:
            item.move_to(ConnectorVarianceStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorVarianceStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_connector_variance("code-547", "label-69")
        item.status = ConnectorVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorVarianceStatus.PLANNED)


class MemoryConnectorVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_variance_store()
        item = new_connector_variance("code-547", "label-69")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
