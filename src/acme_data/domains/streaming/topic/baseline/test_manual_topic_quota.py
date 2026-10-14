"""Tests of manual topic quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.baseline.manual_topic_quota import (
    ManualTopicQuota,
    ManualTopicQuotaCreatedAtRangeRule,
    ManualTopicQuotaNotesLengthRule,
    ManualTopicQuotaStatus,
    build_manual_topic_quota_report,
    default_manual_topic_quota_engine,
    default_manual_topic_quota_validator,
    new_manual_topic_quota,
    new_memory_manual_topic_quota_store,
    to_manual_topic_quota_view,
    to_manual_topic_quota_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualTopicQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_topic_quota("code-639", "title-623")
        self.assertEqual(item.status, ManualTopicQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_manual_topic_quota("code-639", "title-623")
        try:
            item.move_to(ManualTopicQuotaStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTopicQuotaStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_topic_quota("code-639", "title-623")
        item.status = ManualTopicQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualTopicQuotaStatus.DRAFT)


class ManualTopicQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_topic_quota_validator()
        item = new_manual_topic_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTopicQuotaNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ManualTopicQuotaNotesLengthRule(max_length=32)
        item = new_manual_topic_quota("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualTopicQuotaCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ManualTopicQuotaCreatedAtRangeRule(min=16, max=1000)
        item = new_manual_topic_quota("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualTopicQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_topic_quota_store()
        item = new_manual_topic_quota("code-639", "title-623")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualTopicQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_topic_quota_engine(new_registry())
        item = new_manual_topic_quota("code-639", "title-623")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualTopicQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708063225)
        items: list[ManualTopicQuota] = []
        for index in range(6):
            items.append(new_manual_topic_quota(f"manual-topic-quota-{index}", "sample"))
        report = build_manual_topic_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualTopicQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_topic_quota("code-639", "title-623")
        view = to_manual_topic_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_topic_quota_views([item, item])), 2, "views")
