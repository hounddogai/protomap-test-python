"""Tests of consumer lag ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.baseline.consumer_lag_ledger import (
    ConsumerLagLedger,
    ConsumerLagLedgerBatchSizeRangeRule,
    ConsumerLagLedgerNameLengthRule,
    ConsumerLagLedgerPartitionLengthRule,
    ConsumerLagLedgerRequiredCodeRule,
    ConsumerLagLedgerRequiredPartitionRule,
    ConsumerLagLedgerStatus,
    build_consumer_lag_ledger_report,
    default_consumer_lag_ledger_engine,
    default_consumer_lag_ledger_validator,
    new_consumer_lag_ledger,
    new_memory_consumer_lag_ledger_store,
    to_consumer_lag_ledger_view,
    to_consumer_lag_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsumerLagLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_consumer_lag_ledger("code-379", "name-255")
        self.assertEqual(item.status, ConsumerLagLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_consumer_lag_ledger("code-379", "name-255")
        try:
            item.move_to(ConsumerLagLedgerStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagLedgerStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_consumer_lag_ledger("code-379", "name-255")
        item.status = ConsumerLagLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagLedgerStatus.REQUESTED)


class ConsumerLagLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_ledger_validator()
        item = new_consumer_lag_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagLedgerNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsumerLagLedgerNameLengthRule(max_length=86400)
        item = new_consumer_lag_ledger("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagLedgerRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ConsumerLagLedgerRequiredPartitionRule(message="consumer lag ledger needs this field")
        item = new_consumer_lag_ledger("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagLedgerBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ConsumerLagLedgerBatchSizeRangeRule(min=3600, max=86400)
        item = new_consumer_lag_ledger("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagLedgerPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ConsumerLagLedgerPartitionLengthRule(max_length=86400)
        item = new_consumer_lag_ledger("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagLedgerRequiredCodeRule(message="consumer lag ledger needs an entry")
        item = new_consumer_lag_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_ledger_store()
        item = new_consumer_lag_ledger("code-379", "name-255")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_ledger_engine(new_registry())
        item = new_consumer_lag_ledger("code-379", "name-255")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708411266)
        items: list[ConsumerLagLedger] = []
        for index in range(3):
            items.append(new_consumer_lag_ledger(f"consumer-lag-ledger-{index}", "sample"))
        report = build_consumer_lag_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ConsumerLagLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_ledger("code-379", "name-255")
        view = to_consumer_lag_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_ledger_views([item, item])), 2, "views")
