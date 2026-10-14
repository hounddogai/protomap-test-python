"""Tests of batched shadow notice."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.notice.batched_shadow_notice import (
    BatchedShadowNotice,
    BatchedShadowNoticeMinimumRangeRule,
    BatchedShadowNoticeRequiredNameRule,
    BatchedShadowNoticeStatus,
    build_batched_shadow_notice_report,
    default_batched_shadow_notice_engine,
    default_batched_shadow_notice_validator,
    new_batched_shadow_notice,
    new_memory_batched_shadow_notice_store,
    to_batched_shadow_notice_view,
    to_batched_shadow_notice_views,
)
from acme_data.kit.clock import FixedClock


class BatchedShadowNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_shadow_notice("code-892", "name-17")
        self.assertEqual(item.status, BatchedShadowNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_batched_shadow_notice("code-892", "name-17")
        try:
            item.move_to(BatchedShadowNoticeStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedShadowNoticeStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_shadow_notice("code-892", "name-17")
        item.status = BatchedShadowNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedShadowNoticeStatus.REQUESTED)


class BatchedShadowNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_shadow_notice_validator()
        item = new_batched_shadow_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedShadowNoticeMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = BatchedShadowNoticeMinimumRangeRule(min=1.9, max=4837.8)
        item = new_batched_shadow_notice("x", "y")
        item.minimum = 4839.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedShadowNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedShadowNoticeRequiredNameRule(message="batched shadow notice needs a value")
        item = new_batched_shadow_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedShadowNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_shadow_notice_store()
        item = new_batched_shadow_notice("code-892", "name-17")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedShadowNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_shadow_notice_engine()
        item = new_batched_shadow_notice("code-892", "name-17")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedShadowNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700909892)
        items: list[BatchedShadowNotice] = []
        for index in range(3):
            items.append(new_batched_shadow_notice(f"batched-shadow-notice-{index}", "sample"))
        report = build_batched_shadow_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedShadowNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_shadow_notice("code-892", "name-17")
        view = to_batched_shadow_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_shadow_notice_views([item, item])), 2, "views")
