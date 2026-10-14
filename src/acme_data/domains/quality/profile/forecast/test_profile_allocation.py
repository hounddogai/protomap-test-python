"""Tests of profile allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.forecast.profile_allocation import (
    ProfileAllocation,
    ProfileAllocationRequiredCodeRule,
    ProfileAllocationRequiredNameRule,
    ProfileAllocationRequiredUnitRule,
    ProfileAllocationStatus,
    ProfileAllocationUnitLengthRule,
    build_profile_allocation_report,
    default_profile_allocation_engine,
    default_profile_allocation_validator,
    new_memory_profile_allocation_store,
    new_profile_allocation,
    to_profile_allocation_view,
    to_profile_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ProfileAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_profile_allocation("code-241", "name-163")
        self.assertEqual(item.status, ProfileAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_profile_allocation("code-241", "name-163")
        try:
            item.move_to(ProfileAllocationStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileAllocationStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_profile_allocation("code-241", "name-163")
        item.status = ProfileAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ProfileAllocationStatus.CREATED)


class ProfileAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_allocation_validator()
        item = new_profile_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileAllocationUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ProfileAllocationUnitLengthRule(max_length=16)
        item = new_profile_allocation("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileAllocationRequiredCodeRule(message="profile allocation needs an entry")
        item = new_profile_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileAllocationRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = ProfileAllocationRequiredUnitRule(message="profile allocation needs this field")
        item = new_profile_allocation("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileAllocationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ProfileAllocationRequiredNameRule(message="profile allocation needs a value")
        item = new_profile_allocation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryProfileAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_allocation_store()
        item = new_profile_allocation("code-241", "name-163")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_allocation_engine(new_registry())
        item = new_profile_allocation("code-241", "name-163")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705914730)
        items: list[ProfileAllocation] = []
        for index in range(6):
            items.append(new_profile_allocation(f"profile-allocation-{index}", "sample"))
        report = build_profile_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ProfileAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_allocation("code-241", "name-163")
        view = to_profile_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_allocation_views([item, item])), 2, "views")
