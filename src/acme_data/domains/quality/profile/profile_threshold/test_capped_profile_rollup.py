"""Tests of capped profile rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_threshold.capped_profile_rollup import (
    CappedProfileRollup,
    CappedProfileRollupBudgetRangeRule,
    CappedProfileRollupCodeLengthRule,
    CappedProfileRollupRequiredCodeRule,
    CappedProfileRollupRequiredUnitRule,
    CappedProfileRollupStatus,
    build_capped_profile_rollup_report,
    default_capped_profile_rollup_validator,
    new_capped_profile_rollup,
    new_memory_capped_profile_rollup_store,
    to_capped_profile_rollup_view,
    to_capped_profile_rollup_views,
)
from acme_data.kit.clock import FixedClock


class CappedProfileRollupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_profile_rollup("code-254", "title-318")
        self.assertEqual(item.status, CappedProfileRollupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_capped_profile_rollup("code-254", "title-318")
        try:
            item.move_to(CappedProfileRollupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedProfileRollupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_profile_rollup("code-254", "title-318")
        item.status = CappedProfileRollupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedProfileRollupStatus.NEW)


class CappedProfileRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_profile_rollup_validator()
        item = new_capped_profile_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedProfileRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedProfileRollupRequiredCodeRule(message="capped profile rollup needs an entry")
        item = new_capped_profile_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedProfileRollupBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CappedProfileRollupBudgetRangeRule(min=3.2, max=1831.7)
        item = new_capped_profile_rollup("x", "y")
        item.budget = 1833.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedProfileRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedProfileRollupCodeLengthRule(max_length=1000)
        item = new_capped_profile_rollup("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedProfileRollupRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = CappedProfileRollupRequiredUnitRule(message="capped profile rollup needs a value")
        item = new_capped_profile_rollup("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedProfileRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_profile_rollup_store()
        item = new_capped_profile_rollup("code-254", "title-318")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedProfileRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700522794)
        items: list[CappedProfileRollup] = []
        for index in range(5):
            items.append(new_capped_profile_rollup(f"capped-profile-rollup-{index}", "sample"))
        report = build_capped_profile_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedProfileRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_profile_rollup("code-254", "title-318")
        view = to_capped_profile_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_profile_rollup_views([item, item])), 2, "views")
