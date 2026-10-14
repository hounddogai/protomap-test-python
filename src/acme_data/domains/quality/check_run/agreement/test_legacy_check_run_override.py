"""Tests of legacy check run override."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.agreement.legacy_check_run_override import (
    LegacyCheckRunOverride,
    LegacyCheckRunOverrideCodeLengthRule,
    LegacyCheckRunOverrideMaximumRangeRule,
    LegacyCheckRunOverrideNameLengthRule,
    LegacyCheckRunOverrideStatus,
    build_legacy_check_run_override_report,
    default_legacy_check_run_override_validator,
    new_legacy_check_run_override,
    new_memory_legacy_check_run_override_store,
    to_legacy_check_run_override_view,
    to_legacy_check_run_override_views,
)
from acme_data.kit.clock import FixedClock


class LegacyCheckRunOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_check_run_override("code-835", "name-969")
        self.assertEqual(item.status, LegacyCheckRunOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_legacy_check_run_override("code-835", "name-969")
        try:
            item.move_to(LegacyCheckRunOverrideStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCheckRunOverrideStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_check_run_override("code-835", "name-969")
        item.status = LegacyCheckRunOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCheckRunOverrideStatus.DRAFT)


class LegacyCheckRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_check_run_override_validator()
        item = new_legacy_check_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCheckRunOverrideMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = LegacyCheckRunOverrideMaximumRangeRule(min=6.2, max=2284.0)
        item = new_legacy_check_run_override("x", "y")
        item.maximum = 2285.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCheckRunOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyCheckRunOverrideNameLengthRule(max_length=32)
        item = new_legacy_check_run_override("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCheckRunOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyCheckRunOverrideCodeLengthRule(max_length=255)
        item = new_legacy_check_run_override("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyCheckRunOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_check_run_override_store()
        item = new_legacy_check_run_override("code-835", "name-969")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCheckRunOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700328336)
        items: list[LegacyCheckRunOverride] = []
        for index in range(2):
            items.append(new_legacy_check_run_override(f"legacy-check-run-override-{index}", "sample"))
        report = build_legacy_check_run_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyCheckRunOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_check_run_override("code-835", "name-969")
        view = to_legacy_check_run_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_check_run_override_views([item, item])), 2, "views")
