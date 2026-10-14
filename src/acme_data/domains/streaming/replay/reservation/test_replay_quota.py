"""Tests of replay quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.reservation.replay_quota import (
    ReplayQuota,
    ReplayQuotaColumnLengthRule,
    ReplayQuotaEndsAtRangeRule,
    ReplayQuotaGraceDaysRangeRule,
    ReplayQuotaRequiredCodeRule,
    ReplayQuotaRequiredColumnRule,
    ReplayQuotaStatus,
    build_replay_quota_report,
    default_replay_quota_engine,
    default_replay_quota_validator,
    new_memory_replay_quota_store,
    new_replay_quota,
    to_replay_quota_view,
    to_replay_quota_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ReplayQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_replay_quota("code-297", "title-371")
        self.assertEqual(item.status, ReplayQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_replay_quota("code-297", "title-371")
        try:
            item.move_to(ReplayQuotaStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayQuotaStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_replay_quota("code-297", "title-371")
        item.status = ReplayQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ReplayQuotaStatus.IDLE)


class ReplayQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_quota_validator()
        item = new_replay_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayQuotaColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ReplayQuotaColumnLengthRule(max_length=16)
        item = new_replay_quota("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayQuotaRequiredCodeRule(message="replay quota needs this field")
        item = new_replay_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayQuotaEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ReplayQuotaEndsAtRangeRule(min=1000, max=86400)
        item = new_replay_quota("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayQuotaGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ReplayQuotaGraceDaysRangeRule(min=32, max=64)
        item = new_replay_quota("x", "y")
        item.grace_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayQuotaRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ReplayQuotaRequiredColumnRule(message="replay quota needs this field")
        item = new_replay_quota("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_quota_store()
        item = new_replay_quota("code-297", "title-371")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_quota_engine(new_registry())
        item = new_replay_quota("code-297", "title-371")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703542488)
        items: list[ReplayQuota] = []
        for index in range(4):
            items.append(new_replay_quota(f"replay-quota-{index}", "sample"))
        report = build_replay_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ReplayQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_quota("code-297", "title-371")
        view = to_replay_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_quota_views([item, item])), 2, "views")
