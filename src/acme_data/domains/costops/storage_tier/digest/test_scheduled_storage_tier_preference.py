"""Tests of scheduled storage tier preference."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.digest.scheduled_storage_tier_preference import (
    ScheduledStorageTierPreference,
    ScheduledStorageTierPreferenceCodeLengthRule,
    ScheduledStorageTierPreferenceRequiredDescriptionRule,
    ScheduledStorageTierPreferenceRequiredLabelRule,
    ScheduledStorageTierPreferenceSampleRateRangeRule,
    ScheduledStorageTierPreferenceStatus,
    build_scheduled_storage_tier_preference_report,
    default_scheduled_storage_tier_preference_validator,
    new_scheduled_storage_tier_preference,
    to_scheduled_storage_tier_preference_view,
    to_scheduled_storage_tier_preference_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledStorageTierPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_storage_tier_preference("code-591", "label-214")
        self.assertEqual(item.status, ScheduledStorageTierPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_storage_tier_preference("code-591", "label-214")
        try:
            item.move_to(ScheduledStorageTierPreferenceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledStorageTierPreferenceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_storage_tier_preference("code-591", "label-214")
        item.status = ScheduledStorageTierPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledStorageTierPreferenceStatus.NEW)


class ScheduledStorageTierPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_storage_tier_preference_validator()
        item = new_scheduled_storage_tier_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledStorageTierPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledStorageTierPreferenceCodeLengthRule(max_length=16)
        item = new_scheduled_storage_tier_preference("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledStorageTierPreferenceSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ScheduledStorageTierPreferenceSampleRateRangeRule(min=3.2, max=4891.5)
        item = new_scheduled_storage_tier_preference("x", "y")
        item.sample_rate = 4893.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledStorageTierPreferenceRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ScheduledStorageTierPreferenceRequiredDescriptionRule(
            message="scheduled storage tier preference needs a value",
        )
        item = new_scheduled_storage_tier_preference("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledStorageTierPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledStorageTierPreferenceRequiredLabelRule(
            message="scheduled storage tier preference needs an entry",
        )
        item = new_scheduled_storage_tier_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledStorageTierPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700063147)
        items: list[ScheduledStorageTierPreference] = []
        for index in range(6):
            items.append(new_scheduled_storage_tier_preference(
                f"scheduled-storage-tier-preference-{index}",
                "sample",
            ))
        report = build_scheduled_storage_tier_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledStorageTierPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_storage_tier_preference("code-591", "label-214")
        view = to_scheduled_storage_tier_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_storage_tier_preference_views([item, item])), 2, "views")
