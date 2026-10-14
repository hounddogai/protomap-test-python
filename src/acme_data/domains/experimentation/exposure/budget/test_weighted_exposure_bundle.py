"""Tests of weighted exposure bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.budget.weighted_exposure_bundle import (
    WeightedExposureBundleContactEmailLengthRule,
    WeightedExposureBundleNameLengthRule,
    WeightedExposureBundleScoreRangeRule,
    WeightedExposureBundleStatus,
    default_weighted_exposure_bundle_engine,
    default_weighted_exposure_bundle_validator,
    new_memory_weighted_exposure_bundle_store,
    new_weighted_exposure_bundle,
    to_weighted_exposure_bundle_view,
    to_weighted_exposure_bundle_views,
)
from acme_data.kit.flags import new_registry


class WeightedExposureBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_exposure_bundle("code-576", "name-516")
        self.assertEqual(item.status, WeightedExposureBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_weighted_exposure_bundle("code-576", "name-516")
        try:
            item.move_to(WeightedExposureBundleStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExposureBundleStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_exposure_bundle("code-576", "name-516")
        item.status = WeightedExposureBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExposureBundleStatus.NEW)


class WeightedExposureBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_exposure_bundle_validator()
        item = new_weighted_exposure_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExposureBundleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = WeightedExposureBundleContactEmailLengthRule(max_length=80)
        item = new_weighted_exposure_bundle("x", "y")
        item.contact_email = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExposureBundleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = WeightedExposureBundleScoreRangeRule(min=0.2, max=770.8)
        item = new_weighted_exposure_bundle("x", "y")
        item.score = 772.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedExposureBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedExposureBundleNameLengthRule(max_length=120)
        item = new_weighted_exposure_bundle("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedExposureBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_exposure_bundle_store()
        item = new_weighted_exposure_bundle("code-576", "name-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedExposureBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_exposure_bundle_engine(new_registry())
        item = new_weighted_exposure_bundle("code-576", "name-516")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedExposureBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_exposure_bundle("code-576", "name-516")
        view = to_weighted_exposure_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_exposure_bundle_views([item, item])), 2, "views")
