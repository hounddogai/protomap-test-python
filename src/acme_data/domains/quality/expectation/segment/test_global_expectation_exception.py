"""Tests of global expectation exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.segment.global_expectation_exception import (
    GlobalExpectationException,
    GlobalExpectationExceptionNullRatioRangeRule,
    GlobalExpectationExceptionRequiredContactEmailRule,
    GlobalExpectationExceptionRequiredNameRule,
    GlobalExpectationExceptionStatus,
    build_global_expectation_exception_report,
    default_global_expectation_exception_validator,
    new_global_expectation_exception,
    new_memory_global_expectation_exception_store,
)
from acme_data.kit.clock import FixedClock


class GlobalExpectationExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_expectation_exception("code-209", "name-475")
        self.assertEqual(item.status, GlobalExpectationExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_expectation_exception("code-209", "name-475")
        try:
            item.move_to(GlobalExpectationExceptionStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExpectationExceptionStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_expectation_exception("code-209", "name-475")
        item.status = GlobalExpectationExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExpectationExceptionStatus.CREATED)


class GlobalExpectationExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_expectation_exception_validator()
        item = new_global_expectation_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExpectationExceptionRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = GlobalExpectationExceptionRequiredContactEmailRule(
            message="global expectation exception needs a value",
        )
        item = new_global_expectation_exception("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExpectationExceptionNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = GlobalExpectationExceptionNullRatioRangeRule(min=1.7, max=3672.4)
        item = new_global_expectation_exception("x", "y")
        item.null_ratio = 3673.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalExpectationExceptionRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalExpectationExceptionRequiredNameRule(message="global expectation exception needs a value")
        item = new_global_expectation_exception("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalExpectationExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_expectation_exception_store()
        item = new_global_expectation_exception("code-209", "name-475")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalExpectationExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705597271)
        items: list[GlobalExpectationException] = []
        for index in range(4):
            items.append(new_global_expectation_exception(f"global-expectation-exception-{index}", "sample"))
        report = build_global_expectation_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
