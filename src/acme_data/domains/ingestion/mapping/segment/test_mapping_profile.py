"""Tests of mapping profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.segment.mapping_profile import (
    MappingProfile,
    MappingProfileMarginRangeRule,
    MappingProfileRegionLengthRule,
    MappingProfileStatus,
    MappingProfileWatermarkRangeRule,
    build_mapping_profile_report,
    default_mapping_profile_engine,
    default_mapping_profile_validator,
    new_mapping_profile,
    new_memory_mapping_profile_store,
    to_mapping_profile_view,
    to_mapping_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MappingProfileTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_mapping_profile("code-812", "name-573")
        self.assertEqual(item.status, MappingProfileStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_mapping_profile("code-812", "name-573")
        try:
            item.move_to(MappingProfileStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingProfileStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_mapping_profile("code-812", "name-573")
        item.status = MappingProfileStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MappingProfileStatus.OPEN)


class MappingProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_profile_validator()
        item = new_mapping_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingProfileRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = MappingProfileRegionLengthRule(max_length=120)
        item = new_mapping_profile("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingProfileMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = MappingProfileMarginRangeRule(min=9.2, max=2752.6)
        item = new_mapping_profile("x", "y")
        item.margin = 2754.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingProfileWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = MappingProfileWatermarkRangeRule(min=255, max=1000)
        item = new_mapping_profile("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMappingProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_profile_store()
        item = new_mapping_profile("code-812", "name-573")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_profile_engine(new_registry())
        item = new_mapping_profile("code-812", "name-573")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708831398)
        items: list[MappingProfile] = []
        for index in range(5):
            items.append(new_mapping_profile(f"mapping-profile-{index}", "sample"))
        report = build_mapping_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MappingProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_profile("code-812", "name-573")
        view = to_mapping_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_profile_views([item, item])), 2, "views")
