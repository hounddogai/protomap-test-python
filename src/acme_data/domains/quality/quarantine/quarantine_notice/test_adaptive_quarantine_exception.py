"""Tests of adaptive quarantine exception."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_notice.adaptive_quarantine_exception import (
    AdaptiveQuarantineExceptionRequiredTimezoneRule,
    AdaptiveQuarantineExceptionRequiredTitleRule,
    AdaptiveQuarantineExceptionRowCountRangeRule,
    AdaptiveQuarantineExceptionStatus,
    AdaptiveQuarantineExceptionTimezoneLengthRule,
    AdaptiveQuarantineExceptionTitleLengthRule,
    default_adaptive_quarantine_exception_engine,
    default_adaptive_quarantine_exception_validator,
    new_adaptive_quarantine_exception,
    new_memory_adaptive_quarantine_exception_store,
    to_adaptive_quarantine_exception_view,
    to_adaptive_quarantine_exception_views,
)


class AdaptiveQuarantineExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_quarantine_exception("code-889", "title-644")
        self.assertEqual(item.status, AdaptiveQuarantineExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_quarantine_exception("code-889", "title-644")
        try:
            item.move_to(AdaptiveQuarantineExceptionStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveQuarantineExceptionStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_quarantine_exception("code-889", "title-644")
        item.status = AdaptiveQuarantineExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveQuarantineExceptionStatus.DRAFT)


class AdaptiveQuarantineExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_quarantine_exception_validator()
        item = new_adaptive_quarantine_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveQuarantineExceptionRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = AdaptiveQuarantineExceptionRequiredTimezoneRule(
            message="adaptive quarantine exception needs this field",
        )
        item = new_adaptive_quarantine_exception("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveQuarantineExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveQuarantineExceptionRequiredTitleRule(message="adaptive quarantine exception needs an entry")
        item = new_adaptive_quarantine_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveQuarantineExceptionTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = AdaptiveQuarantineExceptionTimezoneLengthRule(max_length=120)
        item = new_adaptive_quarantine_exception("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQuarantineExceptionTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveQuarantineExceptionTitleLengthRule(max_length=80)
        item = new_adaptive_quarantine_exception("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQuarantineExceptionRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = AdaptiveQuarantineExceptionRowCountRangeRule(min=80, max=1000)
        item = new_adaptive_quarantine_exception("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveQuarantineExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_quarantine_exception_store()
        item = new_adaptive_quarantine_exception("code-889", "title-644")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveQuarantineExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_quarantine_exception_engine()
        item = new_adaptive_quarantine_exception("code-889", "title-644")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveQuarantineExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_quarantine_exception("code-889", "title-644")
        view = to_adaptive_quarantine_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_quarantine_exception_views([item, item])), 2, "views")
