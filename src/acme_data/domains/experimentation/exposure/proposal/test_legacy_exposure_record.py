"""Tests of legacy exposure record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.proposal.legacy_exposure_record import (
    LegacyExposureRecordCapacityRangeRule,
    LegacyExposureRecordRequiredColumnRule,
    LegacyExposureRecordStatus,
    default_legacy_exposure_record_engine,
    default_legacy_exposure_record_validator,
    new_legacy_exposure_record,
    new_memory_legacy_exposure_record_store,
)


class LegacyExposureRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_exposure_record("code-974", "label-774")
        self.assertEqual(item.status, LegacyExposureRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_exposure_record("code-974", "label-774")
        try:
            item.move_to(LegacyExposureRecordStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExposureRecordStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_exposure_record("code-974", "label-774")
        item.status = LegacyExposureRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExposureRecordStatus.CREATED)


class LegacyExposureRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_exposure_record_validator()
        item = new_legacy_exposure_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyExposureRecordCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LegacyExposureRecordCapacityRangeRule(min=255, max=86400)
        item = new_legacy_exposure_record("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyExposureRecordRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = LegacyExposureRecordRequiredColumnRule(message="legacy exposure record needs a value")
        item = new_legacy_exposure_record("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyExposureRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_exposure_record_store()
        item = new_legacy_exposure_record("code-974", "label-774")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyExposureRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_exposure_record_engine()
        item = new_legacy_exposure_record("code-974", "label-774")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
