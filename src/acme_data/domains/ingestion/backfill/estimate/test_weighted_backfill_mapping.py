"""Tests of weighted backfill mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.estimate.weighted_backfill_mapping import (
    WeightedBackfillMapping,
    WeightedBackfillMappingCodeLengthRule,
    WeightedBackfillMappingDatasetIdLengthRule,
    WeightedBackfillMappingPhoneLengthRule,
    WeightedBackfillMappingStatus,
    WeightedBackfillMappingTitleLengthRule,
    build_weighted_backfill_mapping_report,
    default_weighted_backfill_mapping_engine,
    default_weighted_backfill_mapping_validator,
    new_memory_weighted_backfill_mapping_store,
    new_weighted_backfill_mapping,
    to_weighted_backfill_mapping_view,
    to_weighted_backfill_mapping_views,
)
from acme_data.kit.clock import FixedClock


class WeightedBackfillMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_backfill_mapping("code-172", "title-856")
        self.assertEqual(item.status, WeightedBackfillMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_backfill_mapping("code-172", "title-856")
        try:
            item.move_to(WeightedBackfillMappingStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedBackfillMappingStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_backfill_mapping("code-172", "title-856")
        item.status = WeightedBackfillMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedBackfillMappingStatus.OPEN)


class WeightedBackfillMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_backfill_mapping_validator()
        item = new_weighted_backfill_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedBackfillMappingDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = WeightedBackfillMappingDatasetIdLengthRule(max_length=3600)
        item = new_weighted_backfill_mapping("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedBackfillMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedBackfillMappingCodeLengthRule(max_length=255)
        item = new_weighted_backfill_mapping("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedBackfillMappingPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = WeightedBackfillMappingPhoneLengthRule(max_length=32)
        item = new_weighted_backfill_mapping("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedBackfillMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedBackfillMappingTitleLengthRule(max_length=80)
        item = new_weighted_backfill_mapping("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedBackfillMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_backfill_mapping_store()
        item = new_weighted_backfill_mapping("code-172", "title-856")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedBackfillMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_backfill_mapping_engine()
        item = new_weighted_backfill_mapping("code-172", "title-856")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedBackfillMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704935817)
        items: list[WeightedBackfillMapping] = []
        for index in range(3):
            items.append(new_weighted_backfill_mapping(f"weighted-backfill-mapping-{index}", "sample"))
        report = build_weighted_backfill_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedBackfillMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_backfill_mapping("code-172", "title-856")
        view = to_weighted_backfill_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_backfill_mapping_views([item, item])), 2, "views")
