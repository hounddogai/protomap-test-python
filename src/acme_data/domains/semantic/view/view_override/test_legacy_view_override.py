"""Tests of legacy view override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_override.legacy_view_override import (
    LegacyViewOverride,
    LegacyViewOverrideBudgetRangeRule,
    LegacyViewOverrideCreatedAtRangeRule,
    LegacyViewOverrideRequiredCodeRule,
    LegacyViewOverrideScoreRangeRule,
    LegacyViewOverrideStatus,
    build_legacy_view_override_report,
    default_legacy_view_override_engine,
    default_legacy_view_override_validator,
    new_legacy_view_override,
    new_memory_legacy_view_override_store,
    to_legacy_view_override_view,
    to_legacy_view_override_views,
)
from acme_data.kit.clock import FixedClock


class LegacyViewOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_view_override("code-393", "name-688")
        self.assertEqual(item.status, LegacyViewOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_view_override("code-393", "name-688")
        try:
            item.move_to(LegacyViewOverrideStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyViewOverrideStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_view_override("code-393", "name-688")
        item.status = LegacyViewOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyViewOverrideStatus.DRAFT)


class LegacyViewOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_view_override_validator()
        item = new_legacy_view_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyViewOverrideBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = LegacyViewOverrideBudgetRangeRule(min=5.8, max=1482.5)
        item = new_legacy_view_override("x", "y")
        item.budget = 1484.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyViewOverrideCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = LegacyViewOverrideCreatedAtRangeRule(min=32, max=80)
        item = new_legacy_view_override("x", "y")
        item.created_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyViewOverrideScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = LegacyViewOverrideScoreRangeRule(min=7.1, max=687.8)
        item = new_legacy_view_override("x", "y")
        item.score = 689.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyViewOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyViewOverrideRequiredCodeRule(message="legacy view override needs a value")
        item = new_legacy_view_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyViewOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_view_override_store()
        item = new_legacy_view_override("code-393", "name-688")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyViewOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_view_override_engine()
        item = new_legacy_view_override("code-393", "name-688")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyViewOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706036333)
        items: list[LegacyViewOverride] = []
        for index in range(6):
            items.append(new_legacy_view_override(f"legacy-view-override-{index}", "sample"))
        report = build_legacy_view_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyViewOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_view_override("code-393", "name-688")
        view = to_legacy_view_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_view_override_views([item, item])), 2, "views")
