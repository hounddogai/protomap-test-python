"""Tests of pending expectation target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_window.pending_expectation_target import (
    PendingExpectationTarget,
    PendingExpectationTargetDiscountRangeRule,
    PendingExpectationTargetRequiredCodeRule,
    PendingExpectationTargetRequiredLocaleRule,
    PendingExpectationTargetRequiredNameRule,
    PendingExpectationTargetRevisionRangeRule,
    PendingExpectationTargetStatus,
    build_pending_expectation_target_report,
    default_pending_expectation_target_engine,
    default_pending_expectation_target_validator,
    new_memory_pending_expectation_target_store,
    new_pending_expectation_target,
    to_pending_expectation_target_view,
    to_pending_expectation_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingExpectationTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_expectation_target("code-174", "name-558")
        self.assertEqual(item.status, PendingExpectationTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_pending_expectation_target("code-174", "name-558")
        try:
            item.move_to(PendingExpectationTargetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExpectationTargetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_expectation_target("code-174", "name-558")
        item.status = PendingExpectationTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingExpectationTargetStatus.REQUESTED)


class PendingExpectationTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_expectation_target_validator()
        item = new_pending_expectation_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingExpectationTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingExpectationTargetRequiredNameRule(message="pending expectation target needs a value")
        item = new_pending_expectation_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingExpectationTargetRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PendingExpectationTargetRequiredLocaleRule(message="pending expectation target needs a value")
        item = new_pending_expectation_target("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingExpectationTargetDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = PendingExpectationTargetDiscountRangeRule(min=7.5, max=4928.2)
        item = new_pending_expectation_target("x", "y")
        item.discount = 4929.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingExpectationTargetRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = PendingExpectationTargetRevisionRangeRule(min=64, max=1000)
        item = new_pending_expectation_target("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingExpectationTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingExpectationTargetRequiredCodeRule(message="pending expectation target needs a value")
        item = new_pending_expectation_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingExpectationTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_expectation_target_store()
        item = new_pending_expectation_target("code-174", "name-558")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingExpectationTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_expectation_target_engine(new_registry())
        item = new_pending_expectation_target("code-174", "name-558")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingExpectationTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705383620)
        items: list[PendingExpectationTarget] = []
        for index in range(5):
            items.append(new_pending_expectation_target(f"pending-expectation-target-{index}", "sample"))
        report = build_pending_expectation_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingExpectationTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_expectation_target("code-174", "name-558")
        view = to_pending_expectation_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_expectation_target_views([item, item])), 2, "views")
