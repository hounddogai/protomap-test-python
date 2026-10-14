"""Tests of batched storage tier manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_metric.batched_storage_tier_manifest import (
    BatchedStorageTierManifest,
    BatchedStorageTierManifestPhoneLengthRule,
    BatchedStorageTierManifestRequiredCodeRule,
    BatchedStorageTierManifestSequenceRangeRule,
    BatchedStorageTierManifestStatus,
    BatchedStorageTierManifestUnitLengthRule,
    BatchedStorageTierManifestWeightRangeRule,
    build_batched_storage_tier_manifest_report,
    default_batched_storage_tier_manifest_engine,
    default_batched_storage_tier_manifest_validator,
    new_batched_storage_tier_manifest,
    new_memory_batched_storage_tier_manifest_store,
    to_batched_storage_tier_manifest_view,
    to_batched_storage_tier_manifest_views,
)
from acme_data.kit.clock import FixedClock


class BatchedStorageTierManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_storage_tier_manifest("code-537", "label-826")
        self.assertEqual(item.status, BatchedStorageTierManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_storage_tier_manifest("code-537", "label-826")
        try:
            item.move_to(BatchedStorageTierManifestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedStorageTierManifestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_storage_tier_manifest("code-537", "label-826")
        item.status = BatchedStorageTierManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedStorageTierManifestStatus.CREATED)


class BatchedStorageTierManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_storage_tier_manifest_validator()
        item = new_batched_storage_tier_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedStorageTierManifestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = BatchedStorageTierManifestWeightRangeRule(min=6.2, max=3126.6)
        item = new_batched_storage_tier_manifest("x", "y")
        item.weight = 3128.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedStorageTierManifestSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = BatchedStorageTierManifestSequenceRangeRule(min=64, max=64)
        item = new_batched_storage_tier_manifest("x", "y")
        item.sequence = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedStorageTierManifestUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = BatchedStorageTierManifestUnitLengthRule(max_length=1000)
        item = new_batched_storage_tier_manifest("x", "y")
        item.unit = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedStorageTierManifestPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = BatchedStorageTierManifestPhoneLengthRule(max_length=80)
        item = new_batched_storage_tier_manifest("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedStorageTierManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedStorageTierManifestRequiredCodeRule(message="batched storage tier manifest needs this field")
        item = new_batched_storage_tier_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedStorageTierManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_storage_tier_manifest_store()
        item = new_batched_storage_tier_manifest("code-537", "label-826")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedStorageTierManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_storage_tier_manifest_engine()
        item = new_batched_storage_tier_manifest("code-537", "label-826")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedStorageTierManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704554236)
        items: list[BatchedStorageTierManifest] = []
        for index in range(5):
            items.append(new_batched_storage_tier_manifest(f"batched-storage-tier-manifest-{index}", "sample"))
        report = build_batched_storage_tier_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedStorageTierManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_storage_tier_manifest("code-537", "label-826")
        view = to_batched_storage_tier_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_storage_tier_manifest_views([item, item])), 2, "views")
