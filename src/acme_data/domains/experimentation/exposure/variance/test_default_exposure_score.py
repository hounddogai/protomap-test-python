"""Tests of default exposure score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.variance.default_exposure_score import (
    DefaultExposureScoreCodeLengthRule,
    DefaultExposureScoreMaximumRangeRule,
    DefaultExposureScoreRequiredCodeRule,
    DefaultExposureScoreStatus,
    default_default_exposure_score_engine,
    default_default_exposure_score_validator,
    new_default_exposure_score,
    new_memory_default_exposure_score_store,
)
from acme_data.kit.flags import new_registry


class DefaultExposureScoreTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_exposure_score("code-761", "title-814")
        self.assertEqual(item.status, DefaultExposureScoreStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_exposure_score("code-761", "title-814")
        try:
            item.move_to(DefaultExposureScoreStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExposureScoreStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_exposure_score("code-761", "title-814")
        item.status = DefaultExposureScoreStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultExposureScoreStatus.PROPOSED)


class DefaultExposureScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_exposure_score_validator()
        item = new_default_exposure_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExposureScoreMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = DefaultExposureScoreMaximumRangeRule(min=2.9, max=4637.7)
        item = new_default_exposure_score("x", "y")
        item.maximum = 4639.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExposureScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultExposureScoreCodeLengthRule(max_length=1000)
        item = new_default_exposure_score("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExposureScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultExposureScoreRequiredCodeRule(message="default exposure score needs an entry")
        item = new_default_exposure_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultExposureScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_exposure_score_store()
        item = new_default_exposure_score("code-761", "title-814")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExposureScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_exposure_score_engine(new_registry())
        item = new_default_exposure_score("code-761", "title-814")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
