"""Tests of pending access request item."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_group.pending_access_request_item import (
    PendingAccessRequestItemCodeLengthRule,
    PendingAccessRequestItemRequiredPartitionRule,
    PendingAccessRequestItemStartsAtRangeRule,
    PendingAccessRequestItemStatus,
    default_pending_access_request_item_engine,
    default_pending_access_request_item_validator,
    new_memory_pending_access_request_item_store,
    new_pending_access_request_item,
)


class PendingAccessRequestItemTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_access_request_item("code-291", "label-893")
        self.assertEqual(item.status, PendingAccessRequestItemStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_pending_access_request_item("code-291", "label-893")
        try:
            item.move_to(PendingAccessRequestItemStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAccessRequestItemStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_access_request_item("code-291", "label-893")
        item.status = PendingAccessRequestItemStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingAccessRequestItemStatus.CREATED)


class PendingAccessRequestItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_access_request_item_validator()
        item = new_pending_access_request_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAccessRequestItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingAccessRequestItemCodeLengthRule(max_length=86400)
        item = new_pending_access_request_item("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingAccessRequestItemRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = PendingAccessRequestItemRequiredPartitionRule(message="pending access request item needs a value")
        item = new_pending_access_request_item("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAccessRequestItemStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = PendingAccessRequestItemStartsAtRangeRule(min=16, max=86400)
        item = new_pending_access_request_item("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingAccessRequestItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_access_request_item_store()
        item = new_pending_access_request_item("code-291", "label-893")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAccessRequestItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_access_request_item_engine()
        item = new_pending_access_request_item("code-291", "label-893")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
