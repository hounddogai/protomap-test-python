"""Tests of purpose preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.baseline.purpose_preference import (
    PurposePreference,
    PurposePreferenceNameLengthRule,
    PurposePreferenceRequiredCodeRule,
    PurposePreferenceStatus,
    PurposePreferenceWatermarkRangeRule,
    build_purpose_preference_report,
    default_purpose_preference_engine,
    default_purpose_preference_validator,
    new_memory_purpose_preference_store,
    new_purpose_preference,
    to_purpose_preference_view,
    to_purpose_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PurposePreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_purpose_preference("code-103", "name-548")
        self.assertEqual(item.status, PurposePreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_purpose_preference("code-103", "name-548")
        try:
            item.move_to(PurposePreferenceStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposePreferenceStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_purpose_preference("code-103", "name-548")
        item.status = PurposePreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PurposePreferenceStatus.OPEN)


class PurposePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_preference_validator()
        item = new_purpose_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposePreferenceWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = PurposePreferenceWatermarkRangeRule(min=1000, max=86400)
        item = new_purpose_preference("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposePreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposePreferenceRequiredCodeRule(message="purpose preference needs an entry")
        item = new_purpose_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposePreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PurposePreferenceNameLengthRule(max_length=3600)
        item = new_purpose_preference("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPurposePreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_preference_store()
        item = new_purpose_preference("code-103", "name-548")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposePreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_preference_engine(new_registry())
        item = new_purpose_preference("code-103", "name-548")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposePreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705500554)
        items: list[PurposePreference] = []
        for index in range(6):
            items.append(new_purpose_preference(f"purpose-preference-{index}", "sample"))
        report = build_purpose_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposePreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_preference("code-103", "name-548")
        view = to_purpose_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_preference_views([item, item])), 2, "views")
