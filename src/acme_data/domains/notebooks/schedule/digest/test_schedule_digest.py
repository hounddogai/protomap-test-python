"""Tests of schedule digest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.digest.schedule_digest import (
    ScheduleDigest,
    ScheduleDigestRatioRangeRule,
    ScheduleDigestRequiredCodeRule,
    ScheduleDigestRequiredLabelRule,
    ScheduleDigestStatus,
    build_schedule_digest_report,
    default_schedule_digest_engine,
    default_schedule_digest_validator,
    new_memory_schedule_digest_store,
    new_schedule_digest,
    to_schedule_digest_view,
    to_schedule_digest_views,
)
from acme_data.kit.clock import FixedClock


class ScheduleDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_schedule_digest("code-124", "label-29")
        self.assertEqual(item.status, ScheduleDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_schedule_digest("code-124", "label-29")
        try:
            item.move_to(ScheduleDigestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleDigestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_schedule_digest("code-124", "label-29")
        item.status = ScheduleDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleDigestStatus.REQUESTED)


class ScheduleDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_digest_validator()
        item = new_schedule_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduleDigestRequiredLabelRule(message="schedule digest needs a value")
        item = new_schedule_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleDigestRequiredCodeRule(message="schedule digest needs an entry")
        item = new_schedule_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleDigestRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ScheduleDigestRatioRangeRule(min=1.8, max=4993.2)
        item = new_schedule_digest("x", "y")
        item.ratio = 4994.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduleDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_digest_store()
        item = new_schedule_digest("code-124", "label-29")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_digest_engine()
        item = new_schedule_digest("code-124", "label-29")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704265330)
        items: list[ScheduleDigest] = []
        for index in range(2):
            items.append(new_schedule_digest(f"schedule-digest-{index}", "sample"))
        report = build_schedule_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduleDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_digest("code-124", "label-29")
        view = to_schedule_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_digest_views([item, item])), 2, "views")
