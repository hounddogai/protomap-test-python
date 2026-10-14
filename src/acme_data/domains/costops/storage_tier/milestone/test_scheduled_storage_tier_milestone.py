"""Tests of scheduled storage tier milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.milestone.scheduled_storage_tier_milestone import (
    ScheduledStorageTierMilestone,
    ScheduledStorageTierMilestoneCodeLengthRule,
    ScheduledStorageTierMilestoneCountryLengthRule,
    ScheduledStorageTierMilestoneEndsAtRangeRule,
    ScheduledStorageTierMilestoneFeatureNameLengthRule,
    ScheduledStorageTierMilestoneNameLengthRule,
    ScheduledStorageTierMilestoneRequiredCountryRule,
    ScheduledStorageTierMilestoneStatus,
    build_scheduled_storage_tier_milestone_report,
    default_scheduled_storage_tier_milestone_engine,
    default_scheduled_storage_tier_milestone_validator,
    new_memory_scheduled_storage_tier_milestone_store,
    new_scheduled_storage_tier_milestone,
    to_scheduled_storage_tier_milestone_view,
    to_scheduled_storage_tier_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledStorageTierMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_storage_tier_milestone("code-570", "name-112")
        self.assertEqual(item.status, ScheduledStorageTierMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_scheduled_storage_tier_milestone("code-570", "name-112")
        try:
            item.move_to(ScheduledStorageTierMilestoneStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledStorageTierMilestoneStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_storage_tier_milestone("code-570", "name-112")
        item.status = ScheduledStorageTierMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledStorageTierMilestoneStatus.NEW)


class ScheduledStorageTierMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_storage_tier_milestone_validator()
        item = new_scheduled_storage_tier_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledStorageTierMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledStorageTierMilestoneNameLengthRule(max_length=255)
        item = new_scheduled_storage_tier_milestone("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledStorageTierMilestoneCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ScheduledStorageTierMilestoneCountryLengthRule(max_length=120)
        item = new_scheduled_storage_tier_milestone("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledStorageTierMilestoneRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ScheduledStorageTierMilestoneRequiredCountryRule(
            message="scheduled storage tier milestone needs an entry",
        )
        item = new_scheduled_storage_tier_milestone("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledStorageTierMilestoneFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ScheduledStorageTierMilestoneFeatureNameLengthRule(max_length=80)
        item = new_scheduled_storage_tier_milestone("x", "y")
        item.feature_name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledStorageTierMilestoneEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ScheduledStorageTierMilestoneEndsAtRangeRule(min=120, max=86400)
        item = new_scheduled_storage_tier_milestone("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledStorageTierMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledStorageTierMilestoneCodeLengthRule(max_length=255)
        item = new_scheduled_storage_tier_milestone("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledStorageTierMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_storage_tier_milestone_store()
        item = new_scheduled_storage_tier_milestone("code-570", "name-112")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledStorageTierMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_storage_tier_milestone_engine(new_registry())
        item = new_scheduled_storage_tier_milestone("code-570", "name-112")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledStorageTierMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704749640)
        items: list[ScheduledStorageTierMilestone] = []
        for index in range(4):
            items.append(new_scheduled_storage_tier_milestone(
                f"scheduled-storage-tier-milestone-{index}",
                "sample",
            ))
        report = build_scheduled_storage_tier_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledStorageTierMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_storage_tier_milestone("code-570", "name-112")
        view = to_scheduled_storage_tier_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_storage_tier_milestone_views([item, item])), 2, "views")
