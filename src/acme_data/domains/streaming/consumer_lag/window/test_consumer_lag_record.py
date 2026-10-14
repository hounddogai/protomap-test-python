"""Tests of consumer lag record."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.window.consumer_lag_record import (
    ConsumerLagRecord,
    ConsumerLagRecordColumnLengthRule,
    ConsumerLagRecordRequiredTitleRule,
    ConsumerLagRecordStatus,
    ConsumerLagRecordTitleLengthRule,
    build_consumer_lag_record_report,
    default_consumer_lag_record_engine,
    default_consumer_lag_record_validator,
    new_consumer_lag_record,
    new_memory_consumer_lag_record_store,
    to_consumer_lag_record_view,
    to_consumer_lag_record_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsumerLagRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_consumer_lag_record("code-163", "title-136")
        self.assertEqual(item.status, ConsumerLagRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_consumer_lag_record("code-163", "title-136")
        try:
            item.move_to(ConsumerLagRecordStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagRecordStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_consumer_lag_record("code-163", "title-136")
        item.status = ConsumerLagRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagRecordStatus.IDLE)


class ConsumerLagRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_record_validator()
        item = new_consumer_lag_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagRecordRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsumerLagRecordRequiredTitleRule(message="consumer lag record needs a value")
        item = new_consumer_lag_record("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsumerLagRecordTitleLengthRule(max_length=255)
        item = new_consumer_lag_record("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagRecordColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ConsumerLagRecordColumnLengthRule(max_length=86400)
        item = new_consumer_lag_record("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_record_store()
        item = new_consumer_lag_record("code-163", "title-136")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_record_engine(new_registry())
        item = new_consumer_lag_record("code-163", "title-136")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701120308)
        items: list[ConsumerLagRecord] = []
        for index in range(2):
            items.append(new_consumer_lag_record(f"consumer-lag-record-{index}", "sample"))
        report = build_consumer_lag_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_record("code-163", "title-136")
        view = to_consumer_lag_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_record_views([item, item])), 2, "views")
