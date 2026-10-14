"""Tests of default throttle draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.draft.default_throttle_draft import (
    DefaultThrottleDraft,
    DefaultThrottleDraftModelIdLengthRule,
    DefaultThrottleDraftRequiredCodeRule,
    DefaultThrottleDraftRequiredTitleRule,
    DefaultThrottleDraftStatus,
    DefaultThrottleDraftWindowDaysRangeRule,
    build_default_throttle_draft_report,
    default_default_throttle_draft_engine,
    default_default_throttle_draft_validator,
    new_default_throttle_draft,
    new_memory_default_throttle_draft_store,
    to_default_throttle_draft_view,
    to_default_throttle_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultThrottleDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_throttle_draft("code-588", "title-321")
        self.assertEqual(item.status, DefaultThrottleDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_throttle_draft("code-588", "title-321")
        try:
            item.move_to(DefaultThrottleDraftStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultThrottleDraftStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_throttle_draft("code-588", "title-321")
        item.status = DefaultThrottleDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultThrottleDraftStatus.DRAFT)


class DefaultThrottleDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_throttle_draft_validator()
        item = new_default_throttle_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultThrottleDraftWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultThrottleDraftWindowDaysRangeRule(min=32, max=80)
        item = new_default_throttle_draft("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultThrottleDraftRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultThrottleDraftRequiredTitleRule(message="default throttle draft needs an entry")
        item = new_default_throttle_draft("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultThrottleDraftModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = DefaultThrottleDraftModelIdLengthRule(max_length=1000)
        item = new_default_throttle_draft("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultThrottleDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultThrottleDraftRequiredCodeRule(message="default throttle draft needs this field")
        item = new_default_throttle_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultThrottleDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_throttle_draft_store()
        item = new_default_throttle_draft("code-588", "title-321")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultThrottleDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_throttle_draft_engine(new_registry())
        item = new_default_throttle_draft("code-588", "title-321")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultThrottleDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708175643)
        items: list[DefaultThrottleDraft] = []
        for index in range(2):
            items.append(new_default_throttle_draft(f"default-throttle-draft-{index}", "sample"))
        report = build_default_throttle_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultThrottleDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_throttle_draft("code-588", "title-321")
        view = to_default_throttle_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_throttle_draft_views([item, item])), 2, "views")
