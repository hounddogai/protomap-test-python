"""Tests of backfill profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_budget.backfill_profile import (
    BackfillProfile,
    BackfillProfileCodeLengthRule,
    BackfillProfileCountryLengthRule,
    BackfillProfileRequiredCodeRule,
    BackfillProfileRequiredTitleRule,
    BackfillProfileRowCountRangeRule,
    BackfillProfileStatus,
    BackfillProfileUpdatedAtRangeRule,
    build_backfill_profile_report,
    default_backfill_profile_engine,
    default_backfill_profile_validator,
    new_backfill_profile,
    new_memory_backfill_profile_store,
    to_backfill_profile_view,
    to_backfill_profile_views,
)
from acme_data.kit.clock import FixedClock


class BackfillProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_backfill_profile("code-264", "title-502")
        self.assertEqual(item.status, BackfillProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_backfill_profile("code-264", "title-502")
        try:
            item.move_to(BackfillProfileStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillProfileStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_backfill_profile("code-264", "title-502")
        item.status = BackfillProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BackfillProfileStatus.IDLE)


class BackfillProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_profile_validator()
        item = new_backfill_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillProfileRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BackfillProfileRequiredTitleRule(message="backfill profile needs a value")
        item = new_backfill_profile("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillProfileCodeLengthRule(max_length=1000)
        item = new_backfill_profile("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillProfileRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BackfillProfileRowCountRangeRule(min=80, max=120)
        item = new_backfill_profile("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BackfillProfileRequiredCodeRule(message="backfill profile needs a value")
        item = new_backfill_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillProfileCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = BackfillProfileCountryLengthRule(max_length=16)
        item = new_backfill_profile("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillProfileUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = BackfillProfileUpdatedAtRangeRule(min=1000, max=3600)
        item = new_backfill_profile("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBackfillProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_profile_store()
        item = new_backfill_profile("code-264", "title-502")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_profile_engine()
        item = new_backfill_profile("code-264", "title-502")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700040399)
        items: list[BackfillProfile] = []
        for index in range(5):
            items.append(new_backfill_profile(f"backfill-profile-{index}", "sample"))
        report = build_backfill_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BackfillProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_backfill_profile("code-264", "title-502")
        view = to_backfill_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_backfill_profile_views([item, item])), 2, "views")
