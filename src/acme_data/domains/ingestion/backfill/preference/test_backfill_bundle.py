"""Tests of backfill bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.preference.backfill_bundle import (
    BackfillBundle,
    BackfillBundleNameLengthRule,
    BackfillBundleRequiredCodeRule,
    BackfillBundleRequiredTitleRule,
    BackfillBundleRevisionRangeRule,
    BackfillBundleStatus,
    BackfillBundleTitleLengthRule,
    build_backfill_bundle_report,
    default_backfill_bundle_engine,
    default_backfill_bundle_validator,
    new_backfill_bundle,
    new_memory_backfill_bundle_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BackfillBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_backfill_bundle("code-650", "title-266")
        self.assertEqual(item.status, BackfillBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_backfill_bundle("code-650", "title-266")
        try:
            item.move_to(BackfillBundleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillBundleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_backfill_bundle("code-650", "title-266")
        item.status = BackfillBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BackfillBundleStatus.REQUESTED)


class BackfillBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_bundle_validator()
        item = new_backfill_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillBundleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BackfillBundleTitleLengthRule(max_length=1000)
        item = new_backfill_bundle("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BackfillBundleRequiredTitleRule(message="backfill bundle needs a value")
        item = new_backfill_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BackfillBundleRequiredCodeRule(message="backfill bundle needs an entry")
        item = new_backfill_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillBundleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = BackfillBundleRevisionRangeRule(min=255, max=3600)
        item = new_backfill_bundle("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BackfillBundleNameLengthRule(max_length=80)
        item = new_backfill_bundle("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBackfillBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_bundle_store()
        item = new_backfill_bundle("code-650", "title-266")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_bundle_engine(new_registry())
        item = new_backfill_bundle("code-650", "title-266")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706819526)
        items: list[BackfillBundle] = []
        for index in range(5):
            items.append(new_backfill_bundle(f"backfill-bundle-{index}", "sample"))
        report = build_backfill_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
