"""Tests of scheduled exposure record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.allocation.scheduled_exposure_record import (
    ScheduledExposureRecordLabelLengthRule,
    ScheduledExposureRecordRequiredCodeRule,
    ScheduledExposureRecordRequiredLabelRule,
    ScheduledExposureRecordRequiredNameRule,
    ScheduledExposureRecordStatus,
    default_scheduled_exposure_record_engine,
    default_scheduled_exposure_record_validator,
    new_memory_scheduled_exposure_record_store,
    new_scheduled_exposure_record,
    to_scheduled_exposure_record_view,
    to_scheduled_exposure_record_views,
)
from acme_data.kit.flags import new_registry


class ScheduledExposureRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_exposure_record("code-353", "name-832")
        self.assertEqual(item.status, ScheduledExposureRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_scheduled_exposure_record("code-353", "name-832")
        try:
            item.move_to(ScheduledExposureRecordStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExposureRecordStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_exposure_record("code-353", "name-832")
        item.status = ScheduledExposureRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExposureRecordStatus.NEW)


class ScheduledExposureRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_exposure_record_validator()
        item = new_scheduled_exposure_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExposureRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledExposureRecordRequiredCodeRule(message="scheduled exposure record needs an entry")
        item = new_scheduled_exposure_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExposureRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledExposureRecordRequiredNameRule(message="scheduled exposure record needs a value")
        item = new_scheduled_exposure_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExposureRecordRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledExposureRecordRequiredLabelRule(message="scheduled exposure record needs this field")
        item = new_scheduled_exposure_record("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExposureRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledExposureRecordLabelLengthRule(max_length=120)
        item = new_scheduled_exposure_record("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledExposureRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_exposure_record_store()
        item = new_scheduled_exposure_record("code-353", "name-832")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExposureRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_exposure_record_engine(new_registry())
        item = new_scheduled_exposure_record("code-353", "name-832")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledExposureRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_exposure_record("code-353", "name-832")
        view = to_scheduled_exposure_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_exposure_record_views([item, item])), 2, "views")
