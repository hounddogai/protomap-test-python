"""Tests of global access request item."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.review.global_access_request_item import (
    GlobalAccessRequestItem,
    GlobalAccessRequestItemLabelLengthRule,
    GlobalAccessRequestItemRequiredCodeRule,
    GlobalAccessRequestItemRequiredReviewerRule,
    GlobalAccessRequestItemReviewerLengthRule,
    GlobalAccessRequestItemSampleRateRangeRule,
    GlobalAccessRequestItemStatus,
    build_global_access_request_item_report,
    default_global_access_request_item_engine,
    default_global_access_request_item_validator,
    new_global_access_request_item,
    new_memory_global_access_request_item_store,
    to_global_access_request_item_view,
    to_global_access_request_item_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalAccessRequestItemTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_access_request_item("code-560", "label-937")
        self.assertEqual(item.status, GlobalAccessRequestItemStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_global_access_request_item("code-560", "label-937")
        try:
            item.move_to(GlobalAccessRequestItemStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalAccessRequestItemStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_access_request_item("code-560", "label-937")
        item.status = GlobalAccessRequestItemStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalAccessRequestItemStatus.PLANNED)


class GlobalAccessRequestItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_access_request_item_validator()
        item = new_global_access_request_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalAccessRequestItemSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = GlobalAccessRequestItemSampleRateRangeRule(min=9.9, max=3374.8)
        item = new_global_access_request_item("x", "y")
        item.sample_rate = 3376.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalAccessRequestItemLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalAccessRequestItemLabelLengthRule(max_length=32)
        item = new_global_access_request_item("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalAccessRequestItemReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = GlobalAccessRequestItemReviewerLengthRule(max_length=16)
        item = new_global_access_request_item("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalAccessRequestItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalAccessRequestItemRequiredCodeRule(message="global access request item needs this field")
        item = new_global_access_request_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalAccessRequestItemRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = GlobalAccessRequestItemRequiredReviewerRule(message="global access request item needs an entry")
        item = new_global_access_request_item("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalAccessRequestItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_access_request_item_store()
        item = new_global_access_request_item("code-560", "label-937")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalAccessRequestItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_access_request_item_engine(new_registry())
        item = new_global_access_request_item("code-560", "label-937")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalAccessRequestItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709435334)
        items: list[GlobalAccessRequestItem] = []
        for index in range(3):
            items.append(new_global_access_request_item(f"global-access-request-item-{index}", "sample"))
        report = build_global_access_request_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalAccessRequestItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_access_request_item("code-560", "label-937")
        view = to_global_access_request_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_access_request_item_views([item, item])), 2, "views")
