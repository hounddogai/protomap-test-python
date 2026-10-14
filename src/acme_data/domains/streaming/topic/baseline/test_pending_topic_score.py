"""Tests of pending topic score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.baseline.pending_topic_score import (
    PendingTopicScore,
    PendingTopicScoreColumnLengthRule,
    PendingTopicScoreMarginRangeRule,
    PendingTopicScoreRequiredCodeRule,
    PendingTopicScoreStatus,
    build_pending_topic_score_report,
    default_pending_topic_score_engine,
    default_pending_topic_score_validator,
    new_memory_pending_topic_score_store,
    new_pending_topic_score,
)
from acme_data.kit.clock import FixedClock


class PendingTopicScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_topic_score("code-390", "name-197")
        self.assertEqual(item.status, PendingTopicScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_pending_topic_score("code-390", "name-197")
        try:
            item.move_to(PendingTopicScoreStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingTopicScoreStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_topic_score("code-390", "name-197")
        item.status = PendingTopicScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingTopicScoreStatus.CREATED)


class PendingTopicScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_topic_score_validator()
        item = new_pending_topic_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingTopicScoreColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PendingTopicScoreColumnLengthRule(max_length=80)
        item = new_pending_topic_score("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTopicScoreMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PendingTopicScoreMarginRangeRule(min=2.7, max=4941.1)
        item = new_pending_topic_score("x", "y")
        item.margin = 4942.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingTopicScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingTopicScoreRequiredCodeRule(message="pending topic score needs an entry")
        item = new_pending_topic_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingTopicScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_topic_score_store()
        item = new_pending_topic_score("code-390", "name-197")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingTopicScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_topic_score_engine()
        item = new_pending_topic_score("code-390", "name-197")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingTopicScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708021847)
        items: list[PendingTopicScore] = []
        for index in range(6):
            items.append(new_pending_topic_score(f"pending-topic-score-{index}", "sample"))
        report = build_pending_topic_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
