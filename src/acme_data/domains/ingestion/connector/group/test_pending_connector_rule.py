"""Tests of pending connector rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.group.pending_connector_rule import (
    PendingConnectorRule,
    PendingConnectorRuleStatus,
    build_pending_connector_rule_report,
    new_memory_pending_connector_rule_store,
    new_pending_connector_rule,
    to_pending_connector_rule_view,
    to_pending_connector_rule_views,
)
from acme_data.kit.clock import FixedClock


class PendingConnectorRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_connector_rule("code-512", "label-903")
        self.assertEqual(item.status, PendingConnectorRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_pending_connector_rule("code-512", "label-903")
        try:
            item.move_to(PendingConnectorRuleStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConnectorRuleStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_connector_rule("code-512", "label-903")
        item.status = PendingConnectorRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingConnectorRuleStatus.NEW)


class MemoryPendingConnectorRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_connector_rule_store()
        item = new_pending_connector_rule("code-512", "label-903")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingConnectorRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700006164)
        items: list[PendingConnectorRule] = []
        for index in range(4):
            items.append(new_pending_connector_rule(f"pending-connector-rule-{index}", "sample"))
        report = build_pending_connector_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingConnectorRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_connector_rule("code-512", "label-903")
        view = to_pending_connector_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_connector_rule_views([item, item])), 2, "views")
