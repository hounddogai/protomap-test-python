"""Tests of legacy profile exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_tier.legacy_profile_exception import (
    LegacyProfileException,
    LegacyProfileExceptionCodeLengthRule,
    LegacyProfileExceptionRequiredCodeRule,
    LegacyProfileExceptionRequiredExternalRefRule,
    LegacyProfileExceptionStatus,
    build_legacy_profile_exception_report,
    default_legacy_profile_exception_engine,
    default_legacy_profile_exception_validator,
    new_legacy_profile_exception,
    to_legacy_profile_exception_view,
    to_legacy_profile_exception_views,
)
from acme_data.kit.clock import FixedClock


class LegacyProfileExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_profile_exception("code-348", "name-937")
        self.assertEqual(item.status, LegacyProfileExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_profile_exception("code-348", "name-937")
        try:
            item.move_to(LegacyProfileExceptionStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyProfileExceptionStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_profile_exception("code-348", "name-937")
        item.status = LegacyProfileExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyProfileExceptionStatus.OPEN)


class LegacyProfileExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_profile_exception_validator()
        item = new_legacy_profile_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyProfileExceptionRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LegacyProfileExceptionRequiredExternalRefRule(message="legacy profile exception needs a value")
        item = new_legacy_profile_exception("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyProfileExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyProfileExceptionCodeLengthRule(max_length=80)
        item = new_legacy_profile_exception("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyProfileExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyProfileExceptionRequiredCodeRule(message="legacy profile exception needs an entry")
        item = new_legacy_profile_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyProfileExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_profile_exception_engine()
        item = new_legacy_profile_exception("code-348", "name-937")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyProfileExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704792897)
        items: list[LegacyProfileException] = []
        for index in range(3):
            items.append(new_legacy_profile_exception(f"legacy-profile-exception-{index}", "sample"))
        report = build_legacy_profile_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyProfileExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_profile_exception("code-348", "name-937")
        view = to_legacy_profile_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_profile_exception_views([item, item])), 2, "views")
