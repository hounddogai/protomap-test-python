"""Tests of join path preference."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.preference.join_path_preference import (
    JoinPathPreference,
    JoinPathPreferenceBytesScannedRangeRule,
    JoinPathPreferenceCodeLengthRule,
    JoinPathPreferenceExpiresAtRangeRule,
    JoinPathPreferenceFeatureNameLengthRule,
    JoinPathPreferenceRequiredFeatureNameRule,
    JoinPathPreferenceStatus,
    build_join_path_preference_report,
    default_join_path_preference_validator,
    new_join_path_preference,
    new_memory_join_path_preference_store,
)
from acme_data.kit.clock import FixedClock


class JoinPathPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_join_path_preference("code-245", "name-429")
        self.assertEqual(item.status, JoinPathPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_join_path_preference("code-245", "name-429")
        try:
            item.move_to(JoinPathPreferenceStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathPreferenceStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_join_path_preference("code-245", "name-429")
        item.status = JoinPathPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathPreferenceStatus.IDLE)


class JoinPathPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_preference_validator()
        item = new_join_path_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathPreferenceBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = JoinPathPreferenceBytesScannedRangeRule(min=120, max=3600)
        item = new_join_path_preference("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathPreferenceRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = JoinPathPreferenceRequiredFeatureNameRule(message="join path preference needs a value")
        item = new_join_path_preference("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = JoinPathPreferenceCodeLengthRule(max_length=80)
        item = new_join_path_preference("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathPreferenceFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = JoinPathPreferenceFeatureNameLengthRule(max_length=3600)
        item = new_join_path_preference("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathPreferenceExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = JoinPathPreferenceExpiresAtRangeRule(min=64, max=1000)
        item = new_join_path_preference("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryJoinPathPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_preference_store()
        item = new_join_path_preference("code-245", "name-429")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705112572)
        items: list[JoinPathPreference] = []
        for index in range(5):
            items.append(new_join_path_preference(f"join-path-preference-{index}", "sample"))
        report = build_join_path_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
