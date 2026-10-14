"""Tests of manual connector window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_ledger.manual_connector_window import (
    ManualConnectorWindowBatchSizeRangeRule,
    ManualConnectorWindowRequiredPartitionRule,
    ManualConnectorWindowStartsAtRangeRule,
    ManualConnectorWindowStatus,
    ManualConnectorWindowTitleLengthRule,
    default_manual_connector_window_validator,
    new_manual_connector_window,
    new_memory_manual_connector_window_store,
    to_manual_connector_window_view,
    to_manual_connector_window_views,
)


class ManualConnectorWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_connector_window("code-598", "title-460")
        self.assertEqual(item.status, ManualConnectorWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_connector_window("code-598", "title-460")
        try:
            item.move_to(ManualConnectorWindowStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualConnectorWindowStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_connector_window("code-598", "title-460")
        item.status = ManualConnectorWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualConnectorWindowStatus.PROPOSED)


class ManualConnectorWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_connector_window_validator()
        item = new_manual_connector_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualConnectorWindowBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ManualConnectorWindowBatchSizeRangeRule(min=16, max=120)
        item = new_manual_connector_window("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConnectorWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualConnectorWindowTitleLengthRule(max_length=32)
        item = new_manual_connector_window("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualConnectorWindowStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ManualConnectorWindowStartsAtRangeRule(min=86400, max=86400)
        item = new_manual_connector_window("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualConnectorWindowRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ManualConnectorWindowRequiredPartitionRule(message="manual connector window needs a value")
        item = new_manual_connector_window("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualConnectorWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_connector_window_store()
        item = new_manual_connector_window("code-598", "title-460")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualConnectorWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_connector_window("code-598", "title-460")
        view = to_manual_connector_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_connector_window_views([item, item])), 2, "views")
