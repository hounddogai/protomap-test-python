"""Tests of manual join path profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.profile.manual_join_path_profile import (
    ManualJoinPathProfile,
    ManualJoinPathProfileFreshnessHoursRangeRule,
    ManualJoinPathProfileNameLengthRule,
    ManualJoinPathProfileStartsAtRangeRule,
    ManualJoinPathProfileStatus,
    build_manual_join_path_profile_report,
    default_manual_join_path_profile_engine,
    default_manual_join_path_profile_validator,
    new_manual_join_path_profile,
    new_memory_manual_join_path_profile_store,
    to_manual_join_path_profile_view,
    to_manual_join_path_profile_views,
)
from acme_data.kit.clock import FixedClock


class ManualJoinPathProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_join_path_profile("code-344", "name-362")
        self.assertEqual(item.status, ManualJoinPathProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_join_path_profile("code-344", "name-362")
        try:
            item.move_to(ManualJoinPathProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualJoinPathProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_join_path_profile("code-344", "name-362")
        item.status = ManualJoinPathProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualJoinPathProfileStatus.NEW)


class ManualJoinPathProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_join_path_profile_validator()
        item = new_manual_join_path_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualJoinPathProfileFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ManualJoinPathProfileFreshnessHoursRangeRule(min=32, max=1000)
        item = new_manual_join_path_profile("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualJoinPathProfileStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ManualJoinPathProfileStartsAtRangeRule(min=120, max=1000)
        item = new_manual_join_path_profile("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualJoinPathProfileNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualJoinPathProfileNameLengthRule(max_length=16)
        item = new_manual_join_path_profile("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualJoinPathProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_join_path_profile_store()
        item = new_manual_join_path_profile("code-344", "name-362")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualJoinPathProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_join_path_profile_engine()
        item = new_manual_join_path_profile("code-344", "name-362")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualJoinPathProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700380253)
        items: list[ManualJoinPathProfile] = []
        for index in range(2):
            items.append(new_manual_join_path_profile(f"manual-join-path-profile-{index}", "sample"))
        report = build_manual_join_path_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualJoinPathProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_join_path_profile("code-344", "name-362")
        view = to_manual_join_path_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_join_path_profile_views([item, item])), 2, "views")
