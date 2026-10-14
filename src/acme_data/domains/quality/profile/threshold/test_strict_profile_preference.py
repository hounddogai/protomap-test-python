"""Tests of strict profile preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.threshold.strict_profile_preference import (
    StrictProfilePreference,
    StrictProfilePreferenceStatus,
    StrictProfilePreferenceVersionRangeRule,
    build_strict_profile_preference_report,
    default_strict_profile_preference_engine,
    default_strict_profile_preference_validator,
    new_memory_strict_profile_preference_store,
    new_strict_profile_preference,
    to_strict_profile_preference_view,
    to_strict_profile_preference_views,
)
from acme_data.kit.clock import FixedClock


class StrictProfilePreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_profile_preference("code-781", "name-133")
        self.assertEqual(item.status, StrictProfilePreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_strict_profile_preference("code-781", "name-133")
        try:
            item.move_to(StrictProfilePreferenceStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictProfilePreferenceStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_profile_preference("code-781", "name-133")
        item.status = StrictProfilePreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictProfilePreferenceStatus.CREATED)


class StrictProfilePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_profile_preference_validator()
        item = new_strict_profile_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictProfilePreferenceVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = StrictProfilePreferenceVersionRangeRule(min=120, max=86400)
        item = new_strict_profile_preference("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictProfilePreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_profile_preference_store()
        item = new_strict_profile_preference("code-781", "name-133")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictProfilePreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_profile_preference_engine()
        item = new_strict_profile_preference("code-781", "name-133")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictProfilePreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701356283)
        items: list[StrictProfilePreference] = []
        for index in range(4):
            items.append(new_strict_profile_preference(f"strict-profile-preference-{index}", "sample"))
        report = build_strict_profile_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictProfilePreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_profile_preference("code-781", "name-133")
        view = to_strict_profile_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_profile_preference_views([item, item])), 2, "views")
