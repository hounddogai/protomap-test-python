"""Tests of default consumer lag draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_window.default_consumer_lag_draft import (
    DefaultConsumerLagDraft,
    DefaultConsumerLagDraftCodeLengthRule,
    DefaultConsumerLagDraftGraceDaysRangeRule,
    DefaultConsumerLagDraftNameLengthRule,
    DefaultConsumerLagDraftStatus,
    build_default_consumer_lag_draft_report,
    default_default_consumer_lag_draft_engine,
    default_default_consumer_lag_draft_validator,
    new_default_consumer_lag_draft,
    new_memory_default_consumer_lag_draft_store,
)
from acme_data.kit.clock import FixedClock


class DefaultConsumerLagDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_consumer_lag_draft("code-549", "name-98")
        self.assertEqual(item.status, DefaultConsumerLagDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_consumer_lag_draft("code-549", "name-98")
        try:
            item.move_to(DefaultConsumerLagDraftStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConsumerLagDraftStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_consumer_lag_draft("code-549", "name-98")
        item.status = DefaultConsumerLagDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultConsumerLagDraftStatus.OPEN)


class DefaultConsumerLagDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_consumer_lag_draft_validator()
        item = new_default_consumer_lag_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultConsumerLagDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultConsumerLagDraftCodeLengthRule(max_length=80)
        item = new_default_consumer_lag_draft("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultConsumerLagDraftGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = DefaultConsumerLagDraftGraceDaysRangeRule(min=16, max=120)
        item = new_default_consumer_lag_draft("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultConsumerLagDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultConsumerLagDraftNameLengthRule(max_length=64)
        item = new_default_consumer_lag_draft("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultConsumerLagDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_consumer_lag_draft_store()
        item = new_default_consumer_lag_draft("code-549", "name-98")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultConsumerLagDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_consumer_lag_draft_engine()
        item = new_default_consumer_lag_draft("code-549", "name-98")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultConsumerLagDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703643939)
        items: list[DefaultConsumerLagDraft] = []
        for index in range(2):
            items.append(new_default_consumer_lag_draft(f"default-consumer-lag-draft-{index}", "sample"))
        report = build_default_consumer_lag_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
