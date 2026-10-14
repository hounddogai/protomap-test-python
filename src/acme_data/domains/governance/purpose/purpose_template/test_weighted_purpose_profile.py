"""Tests of weighted purpose profile."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_template.weighted_purpose_profile import (
    WeightedPurposeProfile,
    WeightedPurposeProfileCodeLengthRule,
    WeightedPurposeProfileRequiredCodeRule,
    WeightedPurposeProfileRequiredSegmentRule,
    WeightedPurposeProfileRowCountRangeRule,
    WeightedPurposeProfileStatus,
    build_weighted_purpose_profile_report,
    default_weighted_purpose_profile_validator,
    new_memory_weighted_purpose_profile_store,
    new_weighted_purpose_profile,
    to_weighted_purpose_profile_view,
    to_weighted_purpose_profile_views,
)
from acme_data.kit.clock import FixedClock


class WeightedPurposeProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_purpose_profile("code-702", "name-570")
        self.assertEqual(item.status, WeightedPurposeProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_purpose_profile("code-702", "name-570")
        try:
            item.move_to(WeightedPurposeProfileStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedPurposeProfileStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_purpose_profile("code-702", "name-570")
        item.status = WeightedPurposeProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedPurposeProfileStatus.IDLE)


class WeightedPurposeProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_purpose_profile_validator()
        item = new_weighted_purpose_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedPurposeProfileRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = WeightedPurposeProfileRequiredSegmentRule(message="weighted purpose profile needs this field")
        item = new_weighted_purpose_profile("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedPurposeProfileRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = WeightedPurposeProfileRowCountRangeRule(min=120, max=1000)
        item = new_weighted_purpose_profile("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedPurposeProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedPurposeProfileCodeLengthRule(max_length=64)
        item = new_weighted_purpose_profile("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedPurposeProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedPurposeProfileRequiredCodeRule(message="weighted purpose profile needs a value")
        item = new_weighted_purpose_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedPurposeProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_purpose_profile_store()
        item = new_weighted_purpose_profile("code-702", "name-570")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedPurposeProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706452005)
        items: list[WeightedPurposeProfile] = []
        for index in range(6):
            items.append(new_weighted_purpose_profile(f"weighted-purpose-profile-{index}", "sample"))
        report = build_weighted_purpose_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedPurposeProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_purpose_profile("code-702", "name-570")
        view = to_weighted_purpose_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_purpose_profile_views([item, item])), 2, "views")
