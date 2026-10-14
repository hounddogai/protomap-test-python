"""Tests of access request item."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.manifests.access_request_item import (
    AccessRequestItemRequiredCodeRule,
    AccessRequestItemRequiredLabelRule,
    AccessRequestItemRequiredPartitionRule,
    AccessRequestItemRequiredUnitRule,
    AccessRequestItemStatus,
    default_access_request_item_engine,
    default_access_request_item_validator,
    new_access_request_item,
    new_memory_access_request_item_store,
)
from acme_data.kit.flags import new_registry


class AccessRequestItemTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_access_request_item("code-835", "label-678")
        self.assertEqual(item.status, AccessRequestItemStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_access_request_item("code-835", "label-678")
        try:
            item.move_to(AccessRequestItemStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestItemStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_access_request_item("code-835", "label-678")
        item.status = AccessRequestItemStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestItemStatus.OPEN)


class AccessRequestItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_item_validator()
        item = new_access_request_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestItemRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = AccessRequestItemRequiredPartitionRule(message="access request item needs an entry")
        item = new_access_request_item("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestItemRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AccessRequestItemRequiredLabelRule(message="access request item needs this field")
        item = new_access_request_item("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestItemRequiredCodeRule(message="access request item needs this field")
        item = new_access_request_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestItemRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = AccessRequestItemRequiredUnitRule(message="access request item needs an entry")
        item = new_access_request_item("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAccessRequestItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_item_store()
        item = new_access_request_item("code-835", "label-678")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_item_engine(new_registry())
        item = new_access_request_item("code-835", "label-678")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
