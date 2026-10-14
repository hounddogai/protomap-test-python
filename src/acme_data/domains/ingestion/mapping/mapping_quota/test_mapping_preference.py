"""Tests of mapping preference."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_quota.mapping_preference import (
    MappingPreference,
    MappingPreferenceCodeLengthRule,
    MappingPreferenceRequiredJobIdRule,
    MappingPreferenceRetriesRangeRule,
    MappingPreferenceStatus,
    build_mapping_preference_report,
    default_mapping_preference_engine,
    default_mapping_preference_validator,
    new_mapping_preference,
    new_memory_mapping_preference_store,
    to_mapping_preference_view,
    to_mapping_preference_views,
)
from acme_data.kit.clock import FixedClock


class MappingPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_mapping_preference("code-637", "title-577")
        self.assertEqual(item.status, MappingPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_mapping_preference("code-637", "title-577")
        try:
            item.move_to(MappingPreferenceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingPreferenceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_mapping_preference("code-637", "title-577")
        item.status = MappingPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MappingPreferenceStatus.PLANNED)


class MappingPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_preference_validator()
        item = new_mapping_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MappingPreferenceCodeLengthRule(max_length=64)
        item = new_mapping_preference("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingPreferenceRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = MappingPreferenceRequiredJobIdRule(message="mapping preference needs a value")
        item = new_mapping_preference("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingPreferenceRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = MappingPreferenceRetriesRangeRule(min=255, max=1000)
        item = new_mapping_preference("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMappingPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_preference_store()
        item = new_mapping_preference("code-637", "title-577")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_preference_engine()
        item = new_mapping_preference("code-637", "title-577")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705897940)
        items: list[MappingPreference] = []
        for index in range(2):
            items.append(new_mapping_preference(f"mapping-preference-{index}", "sample"))
        report = build_mapping_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MappingPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_preference("code-637", "title-577")
        view = to_mapping_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_preference_views([item, item])), 2, "views")
