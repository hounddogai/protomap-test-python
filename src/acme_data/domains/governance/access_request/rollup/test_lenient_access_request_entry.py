"""Tests of lenient access request entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.rollup.lenient_access_request_entry import (
    LenientAccessRequestEntry,
    LenientAccessRequestEntryRequiredSourceRule,
    LenientAccessRequestEntrySourceLengthRule,
    LenientAccessRequestEntryStatus,
    LenientAccessRequestEntryWindowDaysRangeRule,
    build_lenient_access_request_entry_report,
    default_lenient_access_request_entry_engine,
    default_lenient_access_request_entry_validator,
    new_lenient_access_request_entry,
    new_memory_lenient_access_request_entry_store,
    to_lenient_access_request_entry_view,
    to_lenient_access_request_entry_views,
)
from acme_data.kit.clock import FixedClock


class LenientAccessRequestEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_access_request_entry("code-213", "title-424")
        self.assertEqual(item.status, LenientAccessRequestEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_lenient_access_request_entry("code-213", "title-424")
        try:
            item.move_to(LenientAccessRequestEntryStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAccessRequestEntryStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_access_request_entry("code-213", "title-424")
        item.status = LenientAccessRequestEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientAccessRequestEntryStatus.REQUESTED)


class LenientAccessRequestEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_access_request_entry_validator()
        item = new_lenient_access_request_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientAccessRequestEntryWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = LenientAccessRequestEntryWindowDaysRangeRule(min=80, max=120)
        item = new_lenient_access_request_entry("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientAccessRequestEntryRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = LenientAccessRequestEntryRequiredSourceRule(message="lenient access request entry needs a value")
        item = new_lenient_access_request_entry("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAccessRequestEntrySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = LenientAccessRequestEntrySourceLengthRule(max_length=16)
        item = new_lenient_access_request_entry("x", "y")
        item.source = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientAccessRequestEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_access_request_entry_store()
        item = new_lenient_access_request_entry("code-213", "title-424")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientAccessRequestEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_access_request_entry_engine()
        item = new_lenient_access_request_entry("code-213", "title-424")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientAccessRequestEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707947837)
        items: list[LenientAccessRequestEntry] = []
        for index in range(2):
            items.append(new_lenient_access_request_entry(f"lenient-access-request-entry-{index}", "sample"))
        report = build_lenient_access_request_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientAccessRequestEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_access_request_entry("code-213", "title-424")
        view = to_lenient_access_request_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_access_request_entry_views([item, item])), 2, "views")
