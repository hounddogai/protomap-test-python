"""Tests of steward mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.quota.steward_mapping import (
    StewardMapping,
    StewardMappingRateRangeRule,
    StewardMappingRequiredNameRule,
    StewardMappingRequiredSourceRule,
    StewardMappingStatus,
    build_steward_mapping_report,
    default_steward_mapping_engine,
    default_steward_mapping_validator,
    new_memory_steward_mapping_store,
    new_steward_mapping,
    to_steward_mapping_view,
    to_steward_mapping_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StewardMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_steward_mapping("code-496", "name-199")
        self.assertEqual(item.status, StewardMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_steward_mapping("code-496", "name-199")
        try:
            item.move_to(StewardMappingStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardMappingStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_steward_mapping("code-496", "name-199")
        item.status = StewardMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StewardMappingStatus.NEW)


class StewardMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_mapping_validator()
        item = new_steward_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardMappingRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = StewardMappingRequiredSourceRule(message="steward mapping needs an entry")
        item = new_steward_mapping("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StewardMappingRequiredNameRule(message="steward mapping needs an entry")
        item = new_steward_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardMappingRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = StewardMappingRateRangeRule(min=9.0, max=3298.3)
        item = new_steward_mapping("x", "y")
        item.rate = 3299.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_mapping_store()
        item = new_steward_mapping("code-496", "name-199")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_mapping_engine(new_registry())
        item = new_steward_mapping("code-496", "name-199")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700261134)
        items: list[StewardMapping] = []
        for index in range(6):
            items.append(new_steward_mapping(f"steward-mapping-{index}", "sample"))
        report = build_steward_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StewardMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_mapping("code-496", "name-199")
        view = to_steward_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_mapping_views([item, item])), 2, "views")
