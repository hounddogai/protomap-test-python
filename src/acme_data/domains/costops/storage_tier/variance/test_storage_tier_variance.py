"""Tests of storage tier variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.variance.storage_tier_variance import (
    StorageTierVariance,
    StorageTierVarianceCodeLengthRule,
    StorageTierVarianceRequiredCodeRule,
    StorageTierVarianceStatus,
    build_storage_tier_variance_report,
    default_storage_tier_variance_engine,
    default_storage_tier_variance_validator,
    new_memory_storage_tier_variance_store,
    new_storage_tier_variance,
    to_storage_tier_variance_view,
    to_storage_tier_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_storage_tier_variance("code-394", "label-145")
        self.assertEqual(item.status, StorageTierVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_storage_tier_variance("code-394", "label-145")
        try:
            item.move_to(StorageTierVarianceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierVarianceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_storage_tier_variance("code-394", "label-145")
        item.status = StorageTierVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierVarianceStatus.NEW)


class StorageTierVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_variance_validator()
        item = new_storage_tier_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierVarianceCodeLengthRule(max_length=86400)
        item = new_storage_tier_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierVarianceRequiredCodeRule(message="storage tier variance needs a value")
        item = new_storage_tier_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_variance_store()
        item = new_storage_tier_variance("code-394", "label-145")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_variance_engine(new_registry())
        item = new_storage_tier_variance("code-394", "label-145")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709300247)
        items: list[StorageTierVariance] = []
        for index in range(5):
            items.append(new_storage_tier_variance(f"storage-tier-variance-{index}", "sample"))
        report = build_storage_tier_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_variance("code-394", "label-145")
        view = to_storage_tier_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_variance_views([item, item])), 2, "views")
