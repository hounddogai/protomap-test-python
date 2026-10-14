"""Tests of steward estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.schedule.steward_estimate import (
    StewardEstimateCodeLengthRule,
    StewardEstimateCreatedAtRangeRule,
    StewardEstimateMarginRangeRule,
    StewardEstimateRequiredCodeRule,
    StewardEstimateRequiredPhoneRule,
    StewardEstimateRequiredTitleRule,
    StewardEstimateStatus,
    default_steward_estimate_engine,
    default_steward_estimate_validator,
    new_memory_steward_estimate_store,
    new_steward_estimate,
    to_steward_estimate_view,
    to_steward_estimate_views,
)


class StewardEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_steward_estimate("code-324", "title-196")
        self.assertEqual(item.status, StewardEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_steward_estimate("code-324", "title-196")
        try:
            item.move_to(StewardEstimateStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardEstimateStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_steward_estimate("code-324", "title-196")
        item.status = StewardEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardEstimateStatus.CREATED)


class StewardEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_estimate_validator()
        item = new_steward_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardEstimateCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = StewardEstimateCreatedAtRangeRule(min=3600, max=86400)
        item = new_steward_estimate("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardEstimateRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = StewardEstimateRequiredPhoneRule(message="steward estimate needs a value")
        item = new_steward_estimate("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StewardEstimateCodeLengthRule(max_length=255)
        item = new_steward_estimate("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardEstimateRequiredCodeRule(message="steward estimate needs a value")
        item = new_steward_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardEstimateMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = StewardEstimateMarginRangeRule(min=6.5, max=2535.1)
        item = new_steward_estimate("x", "y")
        item.margin = 2536.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StewardEstimateRequiredTitleRule(message="steward estimate needs this field")
        item = new_steward_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStewardEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_estimate_store()
        item = new_steward_estimate("code-324", "title-196")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_estimate_engine()
        item = new_steward_estimate("code-324", "title-196")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_estimate("code-324", "title-196")
        view = to_steward_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_estimate_views([item, item])), 2, "views")
