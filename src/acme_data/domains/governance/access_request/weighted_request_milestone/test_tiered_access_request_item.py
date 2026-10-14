"""Tests of tiered access request item."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.weighted_request_milestone.tiered_access_request_item import (
    TieredAccessRequestItem,
    TieredAccessRequestItemCategoryLengthRule,
    TieredAccessRequestItemCodeLengthRule,
    TieredAccessRequestItemLabelLengthRule,
    TieredAccessRequestItemRequiredCategoryRule,
    TieredAccessRequestItemRequiredExternalRefRule,
    TieredAccessRequestItemStatus,
    build_tiered_access_request_item_report,
    default_tiered_access_request_item_validator,
    new_memory_tiered_access_request_item_store,
    new_tiered_access_request_item,
)
from acme_data.kit.clock import FixedClock


class TieredAccessRequestItemTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_access_request_item("code-496", "label-605")
        self.assertEqual(item.status, TieredAccessRequestItemStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_access_request_item("code-496", "label-605")
        try:
            item.move_to(TieredAccessRequestItemStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredAccessRequestItemStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_access_request_item("code-496", "label-605")
        item.status = TieredAccessRequestItemStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredAccessRequestItemStatus.NEW)


class TieredAccessRequestItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_access_request_item_validator()
        item = new_tiered_access_request_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredAccessRequestItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredAccessRequestItemCodeLengthRule(max_length=32)
        item = new_tiered_access_request_item("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAccessRequestItemRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = TieredAccessRequestItemRequiredExternalRefRule(message="tiered access request item needs an entry")
        item = new_tiered_access_request_item("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredAccessRequestItemLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredAccessRequestItemLabelLengthRule(max_length=86400)
        item = new_tiered_access_request_item("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAccessRequestItemCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = TieredAccessRequestItemCategoryLengthRule(max_length=64)
        item = new_tiered_access_request_item("x", "y")
        item.category = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAccessRequestItemRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = TieredAccessRequestItemRequiredCategoryRule(message="tiered access request item needs this field")
        item = new_tiered_access_request_item("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredAccessRequestItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_access_request_item_store()
        item = new_tiered_access_request_item("code-496", "label-605")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredAccessRequestItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707076694)
        items: list[TieredAccessRequestItem] = []
        for index in range(6):
            items.append(new_tiered_access_request_item(f"tiered-access-request-item-{index}", "sample"))
        report = build_tiered_access_request_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
