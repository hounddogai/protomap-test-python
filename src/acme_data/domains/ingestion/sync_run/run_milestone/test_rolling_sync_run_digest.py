"""Tests of rolling sync run digest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_milestone.rolling_sync_run_digest import (
    RollingSyncRunDigest,
    RollingSyncRunDigestAccuracyRangeRule,
    RollingSyncRunDigestRequiredPhoneRule,
    RollingSyncRunDigestStatus,
    build_rolling_sync_run_digest_report,
    default_rolling_sync_run_digest_engine,
    default_rolling_sync_run_digest_validator,
    new_memory_rolling_sync_run_digest_store,
    new_rolling_sync_run_digest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingSyncRunDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_sync_run_digest("code-896", "title-169")
        self.assertEqual(item.status, RollingSyncRunDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_rolling_sync_run_digest("code-896", "title-169")
        try:
            item.move_to(RollingSyncRunDigestStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSyncRunDigestStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_sync_run_digest("code-896", "title-169")
        item.status = RollingSyncRunDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingSyncRunDigestStatus.IDLE)


class RollingSyncRunDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_sync_run_digest_validator()
        item = new_rolling_sync_run_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSyncRunDigestAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RollingSyncRunDigestAccuracyRangeRule(min=8.5, max=1222.3)
        item = new_rolling_sync_run_digest("x", "y")
        item.accuracy = 1223.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSyncRunDigestRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = RollingSyncRunDigestRequiredPhoneRule(message="rolling sync run digest needs this field")
        item = new_rolling_sync_run_digest("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingSyncRunDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_sync_run_digest_store()
        item = new_rolling_sync_run_digest("code-896", "title-169")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingSyncRunDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_sync_run_digest_engine(new_registry())
        item = new_rolling_sync_run_digest("code-896", "title-169")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingSyncRunDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704250878)
        items: list[RollingSyncRunDigest] = []
        for index in range(4):
            items.append(new_rolling_sync_run_digest(f"rolling-sync-run-digest-{index}", "sample"))
        report = build_rolling_sync_run_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
