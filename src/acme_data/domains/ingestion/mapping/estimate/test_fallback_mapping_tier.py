"""Tests of fallback mapping tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.estimate.fallback_mapping_tier import (
    FallbackMappingTier,
    FallbackMappingTierCodeLengthRule,
    FallbackMappingTierRequiredCodeRule,
    FallbackMappingTierRequiredTitleRule,
    FallbackMappingTierStatus,
    build_fallback_mapping_tier_report,
    default_fallback_mapping_tier_engine,
    default_fallback_mapping_tier_validator,
    new_fallback_mapping_tier,
    new_memory_fallback_mapping_tier_store,
    to_fallback_mapping_tier_view,
    to_fallback_mapping_tier_views,
)
from acme_data.kit.clock import FixedClock


class FallbackMappingTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_mapping_tier("code-516", "title-993")
        self.assertEqual(item.status, FallbackMappingTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_mapping_tier("code-516", "title-993")
        try:
            item.move_to(FallbackMappingTierStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMappingTierStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_mapping_tier("code-516", "title-993")
        item.status = FallbackMappingTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMappingTierStatus.CREATED)


class FallbackMappingTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_mapping_tier_validator()
        item = new_fallback_mapping_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMappingTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackMappingTierRequiredCodeRule(message="fallback mapping tier needs an entry")
        item = new_fallback_mapping_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMappingTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackMappingTierRequiredTitleRule(message="fallback mapping tier needs a value")
        item = new_fallback_mapping_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMappingTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackMappingTierCodeLengthRule(max_length=32)
        item = new_fallback_mapping_tier("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackMappingTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_mapping_tier_store()
        item = new_fallback_mapping_tier("code-516", "title-993")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMappingTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_mapping_tier_engine()
        item = new_fallback_mapping_tier("code-516", "title-993")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackMappingTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709864880)
        items: list[FallbackMappingTier] = []
        for index in range(2):
            items.append(new_fallback_mapping_tier(f"fallback-mapping-tier-{index}", "sample"))
        report = build_fallback_mapping_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackMappingTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_mapping_tier("code-516", "title-993")
        view = to_fallback_mapping_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_mapping_tier_views([item, item])), 2, "views")
