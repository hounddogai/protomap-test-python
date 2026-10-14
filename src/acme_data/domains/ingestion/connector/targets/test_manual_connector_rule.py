"""Tests of manual connector rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.targets.manual_connector_rule import (
    ManualConnectorRuleStatus,
    new_manual_connector_rule,
    new_memory_manual_connector_rule_store,
    to_manual_connector_rule_view,
    to_manual_connector_rule_views,
)


class ManualConnectorRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_connector_rule("code-769", "label-947")
        self.assertEqual(item.status, ManualConnectorRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_manual_connector_rule("code-769", "label-947")
        try:
            item.move_to(ManualConnectorRuleStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConnectorRuleStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_connector_rule("code-769", "label-947")
        item.status = ManualConnectorRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualConnectorRuleStatus.REQUESTED)


class MemoryManualConnectorRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_connector_rule_store()
        item = new_manual_connector_rule("code-769", "label-947")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConnectorRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_connector_rule("code-769", "label-947")
        view = to_manual_connector_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_connector_rule_views([item, item])), 2, "views")
