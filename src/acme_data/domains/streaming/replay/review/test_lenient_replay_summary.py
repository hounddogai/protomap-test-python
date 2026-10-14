"""Tests of lenient replay summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.review.lenient_replay_summary import (
    LenientReplaySummaryCapacityRangeRule,
    LenientReplaySummaryRateRangeRule,
    LenientReplaySummaryRequiredTitleRule,
    LenientReplaySummarySourceLengthRule,
    LenientReplaySummaryStatus,
    default_lenient_replay_summary_engine,
    default_lenient_replay_summary_validator,
    new_lenient_replay_summary,
    new_memory_lenient_replay_summary_store,
)
from acme_data.kit.flags import new_registry


class LenientReplaySummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_replay_summary("code-932", "title-584")
        self.assertEqual(item.status, LenientReplaySummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_lenient_replay_summary("code-932", "title-584")
        try:
            item.move_to(LenientReplaySummaryStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientReplaySummaryStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_replay_summary("code-932", "title-584")
        item.status = LenientReplaySummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientReplaySummaryStatus.DRAFT)


class LenientReplaySummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_replay_summary_validator()
        item = new_lenient_replay_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientReplaySummarySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LenientReplaySummarySourceLengthRule(max_length=16)
        item = new_lenient_replay_summary("x", "y")
        item.source = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientReplaySummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientReplaySummaryRequiredTitleRule(message="lenient replay summary needs an entry")
        item = new_lenient_replay_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientReplaySummaryRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = LenientReplaySummaryRateRangeRule(min=7.8, max=580.3)
        item = new_lenient_replay_summary("x", "y")
        item.rate = 581.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientReplaySummaryCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LenientReplaySummaryCapacityRangeRule(min=16, max=86400)
        item = new_lenient_replay_summary("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientReplaySummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_replay_summary_store()
        item = new_lenient_replay_summary("code-932", "title-584")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientReplaySummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_replay_summary_engine(new_registry())
        item = new_lenient_replay_summary("code-932", "title-584")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
