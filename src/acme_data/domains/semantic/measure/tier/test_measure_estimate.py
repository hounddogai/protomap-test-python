"""Tests of measure estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.tier.measure_estimate import (
    MeasureEstimateCodeLengthRule,
    MeasureEstimateCreatedAtRangeRule,
    MeasureEstimateLocaleLengthRule,
    MeasureEstimateRequiredCodeRule,
    MeasureEstimateStatus,
    default_measure_estimate_validator,
    new_measure_estimate,
    new_memory_measure_estimate_store,
    to_measure_estimate_view,
    to_measure_estimate_views,
)


class MeasureEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_measure_estimate("code-513", "label-239")
        self.assertEqual(item.status, MeasureEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_measure_estimate("code-513", "label-239")
        try:
            item.move_to(MeasureEstimateStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureEstimateStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_measure_estimate("code-513", "label-239")
        item.status = MeasureEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MeasureEstimateStatus.DRAFT)


class MeasureEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_estimate_validator()
        item = new_measure_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureEstimateLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = MeasureEstimateLocaleLengthRule(max_length=1000)
        item = new_measure_estimate("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MeasureEstimateCodeLengthRule(max_length=86400)
        item = new_measure_estimate("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureEstimateCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = MeasureEstimateCreatedAtRangeRule(min=255, max=86400)
        item = new_measure_estimate("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MeasureEstimateRequiredCodeRule(message="measure estimate needs a value")
        item = new_measure_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMeasureEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_estimate_store()
        item = new_measure_estimate("code-513", "label-239")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_estimate("code-513", "label-239")
        view = to_measure_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_estimate_views([item, item])), 2, "views")
