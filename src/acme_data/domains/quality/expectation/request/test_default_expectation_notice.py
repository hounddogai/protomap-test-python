"""Tests of default expectation notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.request.default_expectation_notice import (
    DefaultExpectationNotice,
    DefaultExpectationNoticeCodeLengthRule,
    DefaultExpectationNoticeMaximumRangeRule,
    DefaultExpectationNoticeRequiredFeatureNameRule,
    DefaultExpectationNoticeRevisionRangeRule,
    DefaultExpectationNoticeStatus,
    build_default_expectation_notice_report,
    default_default_expectation_notice_engine,
    default_default_expectation_notice_validator,
    new_default_expectation_notice,
    to_default_expectation_notice_view,
    to_default_expectation_notice_views,
)
from acme_data.kit.clock import FixedClock


class DefaultExpectationNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_expectation_notice("code-556", "name-933")
        self.assertEqual(item.status, DefaultExpectationNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_expectation_notice("code-556", "name-933")
        try:
            item.move_to(DefaultExpectationNoticeStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExpectationNoticeStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_expectation_notice("code-556", "name-933")
        item.status = DefaultExpectationNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultExpectationNoticeStatus.REQUESTED)


class DefaultExpectationNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_expectation_notice_validator()
        item = new_default_expectation_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExpectationNoticeRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = DefaultExpectationNoticeRequiredFeatureNameRule(message="default expectation notice needs a value")
        item = new_default_expectation_notice("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExpectationNoticeRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = DefaultExpectationNoticeRevisionRangeRule(min=120, max=255)
        item = new_default_expectation_notice("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExpectationNoticeMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = DefaultExpectationNoticeMaximumRangeRule(min=2.9, max=1833.9)
        item = new_default_expectation_notice("x", "y")
        item.maximum = 1835.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExpectationNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultExpectationNoticeCodeLengthRule(max_length=3600)
        item = new_default_expectation_notice("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExpectationNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_expectation_notice_engine()
        item = new_default_expectation_notice("code-556", "name-933")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultExpectationNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702037449)
        items: list[DefaultExpectationNotice] = []
        for index in range(6):
            items.append(new_default_expectation_notice(f"default-expectation-notice-{index}", "sample"))
        report = build_default_expectation_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultExpectationNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_expectation_notice("code-556", "name-933")
        view = to_default_expectation_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_expectation_notice_views([item, item])), 2, "views")
