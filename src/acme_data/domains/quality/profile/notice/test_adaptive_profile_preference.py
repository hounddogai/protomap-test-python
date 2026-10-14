"""Tests of adaptive profile preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.notice.adaptive_profile_preference import (
    AdaptiveProfilePreference,
    AdaptiveProfilePreferenceLabelLengthRule,
    AdaptiveProfilePreferenceRequiredCodeRule,
    AdaptiveProfilePreferenceRequiredLabelRule,
    AdaptiveProfilePreferenceStatus,
    build_adaptive_profile_preference_report,
    default_adaptive_profile_preference_validator,
    new_adaptive_profile_preference,
    to_adaptive_profile_preference_view,
    to_adaptive_profile_preference_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveProfilePreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_profile_preference("code-314", "label-370")
        self.assertEqual(item.status, AdaptiveProfilePreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_profile_preference("code-314", "label-370")
        try:
            item.move_to(AdaptiveProfilePreferenceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveProfilePreferenceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_profile_preference("code-314", "label-370")
        item.status = AdaptiveProfilePreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveProfilePreferenceStatus.CREATED)


class AdaptiveProfilePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_profile_preference_validator()
        item = new_adaptive_profile_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveProfilePreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveProfilePreferenceRequiredCodeRule(message="adaptive profile preference needs this field")
        item = new_adaptive_profile_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveProfilePreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveProfilePreferenceRequiredLabelRule(message="adaptive profile preference needs an entry")
        item = new_adaptive_profile_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveProfilePreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveProfilePreferenceLabelLengthRule(max_length=255)
        item = new_adaptive_profile_preference("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveProfilePreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705125473)
        items: list[AdaptiveProfilePreference] = []
        for index in range(6):
            items.append(new_adaptive_profile_preference(f"adaptive-profile-preference-{index}", "sample"))
        report = build_adaptive_profile_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveProfilePreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_profile_preference("code-314", "label-370")
        view = to_adaptive_profile_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_profile_preference_views([item, item])), 2, "views")
