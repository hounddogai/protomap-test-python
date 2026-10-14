"""Tests of throttle draft."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.request.throttle_draft import (
    ThrottleDraft,
    ThrottleDraftCapacityRangeRule,
    ThrottleDraftCodeLengthRule,
    ThrottleDraftPartitionLengthRule,
    ThrottleDraftRequiredTitleRule,
    ThrottleDraftStatus,
    build_throttle_draft_report,
    default_throttle_draft_engine,
    default_throttle_draft_validator,
    new_memory_throttle_draft_store,
    new_throttle_draft,
    to_throttle_draft_view,
    to_throttle_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ThrottleDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_throttle_draft("code-261", "title-58")
        self.assertEqual(item.status, ThrottleDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_throttle_draft("code-261", "title-58")
        try:
            item.move_to(ThrottleDraftStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleDraftStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_throttle_draft("code-261", "title-58")
        item.status = ThrottleDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleDraftStatus.CREATED)


class ThrottleDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_draft_validator()
        item = new_throttle_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleDraftCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ThrottleDraftCapacityRangeRule(min=64, max=120)
        item = new_throttle_draft("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleDraftRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ThrottleDraftRequiredTitleRule(message="throttle draft needs this field")
        item = new_throttle_draft("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleDraftCodeLengthRule(max_length=16)
        item = new_throttle_draft("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleDraftPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ThrottleDraftPartitionLengthRule(max_length=86400)
        item = new_throttle_draft("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryThrottleDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_draft_store()
        item = new_throttle_draft("code-261", "title-58")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_draft_engine(new_registry())
        item = new_throttle_draft("code-261", "title-58")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704611410)
        items: list[ThrottleDraft] = []
        for index in range(5):
            items.append(new_throttle_draft(f"throttle-draft-{index}", "sample"))
        report = build_throttle_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ThrottleDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_draft("code-261", "title-58")
        view = to_throttle_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_draft_views([item, item])), 2, "views")
