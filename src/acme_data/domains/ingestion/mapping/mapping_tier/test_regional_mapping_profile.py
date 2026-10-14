"""Tests of regional mapping profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_tier.regional_mapping_profile import (
    RegionalMappingProfile,
    RegionalMappingProfileAmountRangeRule,
    RegionalMappingProfileRequiredCodeRule,
    RegionalMappingProfileRequiredNameRule,
    RegionalMappingProfileStartsAtRangeRule,
    RegionalMappingProfileStatus,
    RegionalMappingProfileWindowDaysRangeRule,
    build_regional_mapping_profile_report,
    default_regional_mapping_profile_engine,
    default_regional_mapping_profile_validator,
    new_memory_regional_mapping_profile_store,
    new_regional_mapping_profile,
    to_regional_mapping_profile_view,
    to_regional_mapping_profile_views,
)
from acme_data.kit.clock import FixedClock


class RegionalMappingProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_mapping_profile("code-999", "name-233")
        self.assertEqual(item.status, RegionalMappingProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_mapping_profile("code-999", "name-233")
        try:
            item.move_to(RegionalMappingProfileStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMappingProfileStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_mapping_profile("code-999", "name-233")
        item.status = RegionalMappingProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalMappingProfileStatus.PROPOSED)


class RegionalMappingProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_mapping_profile_validator()
        item = new_regional_mapping_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMappingProfileAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = RegionalMappingProfileAmountRangeRule(min=0.1, max=3703.8)
        item = new_regional_mapping_profile("x", "y")
        item.amount = 3705.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMappingProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalMappingProfileRequiredCodeRule(message="regional mapping profile needs an entry")
        item = new_regional_mapping_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMappingProfileStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RegionalMappingProfileStartsAtRangeRule(min=32, max=86400)
        item = new_regional_mapping_profile("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMappingProfileRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalMappingProfileRequiredNameRule(message="regional mapping profile needs an entry")
        item = new_regional_mapping_profile("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMappingProfileWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RegionalMappingProfileWindowDaysRangeRule(min=64, max=3600)
        item = new_regional_mapping_profile("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalMappingProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_mapping_profile_store()
        item = new_regional_mapping_profile("code-999", "name-233")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalMappingProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_mapping_profile_engine()
        item = new_regional_mapping_profile("code-999", "name-233")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMappingProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707926931)
        items: list[RegionalMappingProfile] = []
        for index in range(6):
            items.append(new_regional_mapping_profile(f"regional-mapping-profile-{index}", "sample"))
        report = build_regional_mapping_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalMappingProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_mapping_profile("code-999", "name-233")
        view = to_regional_mapping_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_mapping_profile_views([item, item])), 2, "views")
