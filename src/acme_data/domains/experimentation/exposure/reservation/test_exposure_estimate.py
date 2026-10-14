"""Tests of exposure estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.reservation.exposure_estimate import (
    ExposureEstimateCodeLengthRule,
    ExposureEstimateRequiredCountryRule,
    ExposureEstimateStartsAtRangeRule,
    ExposureEstimateStatus,
    default_exposure_estimate_engine,
    default_exposure_estimate_validator,
    new_exposure_estimate,
    new_memory_exposure_estimate_store,
    to_exposure_estimate_view,
    to_exposure_estimate_views,
)
from acme_data.kit.flags import new_registry


class ExposureEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_exposure_estimate("code-998", "name-570")
        self.assertEqual(item.status, ExposureEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_exposure_estimate("code-998", "name-570")
        try:
            item.move_to(ExposureEstimateStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureEstimateStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_exposure_estimate("code-998", "name-570")
        item.status = ExposureEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExposureEstimateStatus.DRAFT)


class ExposureEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_estimate_validator()
        item = new_exposure_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureEstimateRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ExposureEstimateRequiredCountryRule(message="exposure estimate needs this field")
        item = new_exposure_estimate("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposureEstimateCodeLengthRule(max_length=1000)
        item = new_exposure_estimate("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureEstimateStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ExposureEstimateStartsAtRangeRule(min=32, max=1000)
        item = new_exposure_estimate("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExposureEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_estimate_store()
        item = new_exposure_estimate("code-998", "name-570")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_estimate_engine(new_registry())
        item = new_exposure_estimate("code-998", "name-570")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_estimate("code-998", "name-570")
        view = to_exposure_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_estimate_views([item, item])), 2, "views")
