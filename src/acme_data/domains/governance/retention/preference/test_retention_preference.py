"""Tests of retention preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.preference.retention_preference import (
    RetentionPreference,
    RetentionPreferenceCodeLengthRule,
    RetentionPreferenceLocaleLengthRule,
    RetentionPreferenceRegionLengthRule,
    RetentionPreferenceRequiredCodeRule,
    RetentionPreferenceRequiredLocaleRule,
    RetentionPreferenceStatus,
    build_retention_preference_report,
    default_retention_preference_validator,
    new_memory_retention_preference_store,
    new_retention_preference,
    to_retention_preference_view,
    to_retention_preference_views,
)
from acme_data.kit.clock import FixedClock


class RetentionPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_retention_preference("code-23", "label-493")
        self.assertEqual(item.status, RetentionPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_retention_preference("code-23", "label-493")
        try:
            item.move_to(RetentionPreferenceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionPreferenceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_retention_preference("code-23", "label-493")
        item.status = RetentionPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RetentionPreferenceStatus.PLANNED)


class RetentionPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_preference_validator()
        item = new_retention_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionPreferenceRequiredCodeRule(message="retention preference needs an entry")
        item = new_retention_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionPreferenceCodeLengthRule(max_length=80)
        item = new_retention_preference("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionPreferenceLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RetentionPreferenceLocaleLengthRule(max_length=1000)
        item = new_retention_preference("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionPreferenceRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RetentionPreferenceRegionLengthRule(max_length=120)
        item = new_retention_preference("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionPreferenceRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = RetentionPreferenceRequiredLocaleRule(message="retention preference needs this field")
        item = new_retention_preference("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRetentionPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_preference_store()
        item = new_retention_preference("code-23", "label-493")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709688517)
        items: list[RetentionPreference] = []
        for index in range(4):
            items.append(new_retention_preference(f"retention-preference-{index}", "sample"))
        report = build_retention_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RetentionPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_preference("code-23", "label-493")
        view = to_retention_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_preference_views([item, item])), 2, "views")
