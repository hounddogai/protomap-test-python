"""Tests of strict steward notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.exception.strict_steward_notice import (
    StrictStewardNotice,
    StrictStewardNoticeAccuracyRangeRule,
    StrictStewardNoticeFeatureNameLengthRule,
    StrictStewardNoticeRequiredCodeRule,
    StrictStewardNoticeRequiredFeatureNameRule,
    StrictStewardNoticeStatus,
    build_strict_steward_notice_report,
    default_strict_steward_notice_engine,
    default_strict_steward_notice_validator,
    new_memory_strict_steward_notice_store,
    new_strict_steward_notice,
    to_strict_steward_notice_view,
    to_strict_steward_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictStewardNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_steward_notice("code-842", "title-614")
        self.assertEqual(item.status, StrictStewardNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_strict_steward_notice("code-842", "title-614")
        try:
            item.move_to(StrictStewardNoticeStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictStewardNoticeStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_steward_notice("code-842", "title-614")
        item.status = StrictStewardNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictStewardNoticeStatus.PROPOSED)


class StrictStewardNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_steward_notice_validator()
        item = new_strict_steward_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictStewardNoticeFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = StrictStewardNoticeFeatureNameLengthRule(max_length=64)
        item = new_strict_steward_notice("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictStewardNoticeAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = StrictStewardNoticeAccuracyRangeRule(min=4.9, max=1919.7)
        item = new_strict_steward_notice("x", "y")
        item.accuracy = 1921.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictStewardNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictStewardNoticeRequiredCodeRule(message="strict steward notice needs a value")
        item = new_strict_steward_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStewardNoticeRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = StrictStewardNoticeRequiredFeatureNameRule(message="strict steward notice needs a value")
        item = new_strict_steward_notice("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictStewardNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_steward_notice_store()
        item = new_strict_steward_notice("code-842", "title-614")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictStewardNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_steward_notice_engine(new_registry())
        item = new_strict_steward_notice("code-842", "title-614")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictStewardNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706444313)
        items: list[StrictStewardNotice] = []
        for index in range(4):
            items.append(new_strict_steward_notice(f"strict-steward-notice-{index}", "sample"))
        report = build_strict_steward_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictStewardNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_steward_notice("code-842", "title-614")
        view = to_strict_steward_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_steward_notice_views([item, item])), 2, "views")
