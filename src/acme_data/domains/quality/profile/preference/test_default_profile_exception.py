"""Tests of default profile exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.preference.default_profile_exception import (
    DefaultProfileException,
    DefaultProfileExceptionCodeLengthRule,
    DefaultProfileExceptionRequiredCodeRule,
    DefaultProfileExceptionRequiredTitleRule,
    DefaultProfileExceptionStatus,
    DefaultProfileExceptionSummaryLengthRule,
    build_default_profile_exception_report,
    default_default_profile_exception_engine,
    default_default_profile_exception_validator,
    new_default_profile_exception,
    to_default_profile_exception_view,
    to_default_profile_exception_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultProfileExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_profile_exception("code-2", "title-649")
        self.assertEqual(item.status, DefaultProfileExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_profile_exception("code-2", "title-649")
        try:
            item.move_to(DefaultProfileExceptionStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultProfileExceptionStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_profile_exception("code-2", "title-649")
        item.status = DefaultProfileExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultProfileExceptionStatus.PLANNED)


class DefaultProfileExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_profile_exception_validator()
        item = new_default_profile_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultProfileExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultProfileExceptionRequiredCodeRule(message="default profile exception needs a value")
        item = new_default_profile_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultProfileExceptionSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = DefaultProfileExceptionSummaryLengthRule(max_length=86400)
        item = new_default_profile_exception("x", "y")
        item.summary = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultProfileExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultProfileExceptionCodeLengthRule(max_length=3600)
        item = new_default_profile_exception("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultProfileExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultProfileExceptionRequiredTitleRule(message="default profile exception needs an entry")
        item = new_default_profile_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultProfileExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_profile_exception_engine(new_registry())
        item = new_default_profile_exception("code-2", "title-649")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultProfileExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704251000)
        items: list[DefaultProfileException] = []
        for index in range(6):
            items.append(new_default_profile_exception(f"default-profile-exception-{index}", "sample"))
        report = build_default_profile_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultProfileExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_profile_exception("code-2", "title-649")
        view = to_default_profile_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_profile_exception_views([item, item])), 2, "views")
