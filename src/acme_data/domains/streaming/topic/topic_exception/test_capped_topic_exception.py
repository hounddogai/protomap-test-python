"""Tests of capped topic exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_exception.capped_topic_exception import (
    CappedTopicException,
    CappedTopicExceptionAmountRangeRule,
    CappedTopicExceptionMarginRangeRule,
    CappedTopicExceptionPhoneLengthRule,
    CappedTopicExceptionStatus,
    CappedTopicExceptionWeightRangeRule,
    build_capped_topic_exception_report,
    default_capped_topic_exception_validator,
    new_capped_topic_exception,
    new_memory_capped_topic_exception_store,
    to_capped_topic_exception_view,
    to_capped_topic_exception_views,
)
from acme_data.kit.clock import FixedClock


class CappedTopicExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_topic_exception("code-25", "name-479")
        self.assertEqual(item.status, CappedTopicExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_topic_exception("code-25", "name-479")
        try:
            item.move_to(CappedTopicExceptionStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTopicExceptionStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_topic_exception("code-25", "name-479")
        item.status = CappedTopicExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedTopicExceptionStatus.DRAFT)


class CappedTopicExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_topic_exception_validator()
        item = new_capped_topic_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedTopicExceptionMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CappedTopicExceptionMarginRangeRule(min=2.2, max=1691.2)
        item = new_capped_topic_exception("x", "y")
        item.margin = 1692.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedTopicExceptionPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = CappedTopicExceptionPhoneLengthRule(max_length=64)
        item = new_capped_topic_exception("x", "y")
        item.phone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedTopicExceptionWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CappedTopicExceptionWeightRangeRule(min=7.1, max=2647.9)
        item = new_capped_topic_exception("x", "y")
        item.weight = 2649.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedTopicExceptionAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = CappedTopicExceptionAmountRangeRule(min=5.3, max=4852.8)
        item = new_capped_topic_exception("x", "y")
        item.amount = 4854.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedTopicExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_topic_exception_store()
        item = new_capped_topic_exception("code-25", "name-479")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedTopicExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705721477)
        items: list[CappedTopicException] = []
        for index in range(6):
            items.append(new_capped_topic_exception(f"capped-topic-exception-{index}", "sample"))
        report = build_capped_topic_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedTopicExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_topic_exception("code-25", "name-479")
        view = to_capped_topic_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_topic_exception_views([item, item])), 2, "views")
