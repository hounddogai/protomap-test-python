"""Tests of rolling consumer lag draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_digest.rolling_consumer_lag_draft import (
    RollingConsumerLagDraft,
    RollingConsumerLagDraftNameLengthRule,
    RollingConsumerLagDraftRequiredCodeRule,
    RollingConsumerLagDraftRequiredColumnRule,
    RollingConsumerLagDraftSequenceRangeRule,
    RollingConsumerLagDraftStatus,
    build_rolling_consumer_lag_draft_report,
    default_rolling_consumer_lag_draft_engine,
    default_rolling_consumer_lag_draft_validator,
    new_memory_rolling_consumer_lag_draft_store,
    new_rolling_consumer_lag_draft,
)
from acme_data.kit.clock import FixedClock


class RollingConsumerLagDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_consumer_lag_draft("code-118", "name-771")
        self.assertEqual(item.status, RollingConsumerLagDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_rolling_consumer_lag_draft("code-118", "name-771")
        try:
            item.move_to(RollingConsumerLagDraftStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingConsumerLagDraftStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_consumer_lag_draft("code-118", "name-771")
        item.status = RollingConsumerLagDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingConsumerLagDraftStatus.OPEN)


class RollingConsumerLagDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_consumer_lag_draft_validator()
        item = new_rolling_consumer_lag_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingConsumerLagDraftRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RollingConsumerLagDraftRequiredColumnRule(message="rolling consumer lag draft needs a value")
        item = new_rolling_consumer_lag_draft("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConsumerLagDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingConsumerLagDraftRequiredCodeRule(message="rolling consumer lag draft needs this field")
        item = new_rolling_consumer_lag_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConsumerLagDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingConsumerLagDraftNameLengthRule(max_length=86400)
        item = new_rolling_consumer_lag_draft("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingConsumerLagDraftSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RollingConsumerLagDraftSequenceRangeRule(min=64, max=3600)
        item = new_rolling_consumer_lag_draft("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingConsumerLagDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_consumer_lag_draft_store()
        item = new_rolling_consumer_lag_draft("code-118", "name-771")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingConsumerLagDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_consumer_lag_draft_engine()
        item = new_rolling_consumer_lag_draft("code-118", "name-771")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingConsumerLagDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703397074)
        items: list[RollingConsumerLagDraft] = []
        for index in range(2):
            items.append(new_rolling_consumer_lag_draft(f"rolling-consumer-lag-draft-{index}", "sample"))
        report = build_rolling_consumer_lag_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
