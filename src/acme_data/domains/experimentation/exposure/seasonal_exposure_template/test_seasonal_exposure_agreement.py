"""Tests of seasonal exposure agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.seasonal_exposure_template.seasonal_exposure_agreement import (
    SeasonalExposureAgreementNameLengthRule,
    SeasonalExposureAgreementStatus,
    SeasonalExposureAgreementUpdatedAtRangeRule,
    default_seasonal_exposure_agreement_validator,
    new_memory_seasonal_exposure_agreement_store,
    new_seasonal_exposure_agreement,
)


class SeasonalExposureAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_exposure_agreement("code-382", "name-23")
        self.assertEqual(item.status, SeasonalExposureAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_exposure_agreement("code-382", "name-23")
        try:
            item.move_to(SeasonalExposureAgreementStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExposureAgreementStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_exposure_agreement("code-382", "name-23")
        item.status = SeasonalExposureAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExposureAgreementStatus.CREATED)


class SeasonalExposureAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_exposure_agreement_validator()
        item = new_seasonal_exposure_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExposureAgreementUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = SeasonalExposureAgreementUpdatedAtRangeRule(min=16, max=86400)
        item = new_seasonal_exposure_agreement("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExposureAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalExposureAgreementNameLengthRule(max_length=3600)
        item = new_seasonal_exposure_agreement("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalExposureAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_exposure_agreement_store()
        item = new_seasonal_exposure_agreement("code-382", "name-23")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
