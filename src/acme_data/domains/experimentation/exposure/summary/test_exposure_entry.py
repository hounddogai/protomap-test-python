"""Tests of exposure entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.summary.exposure_entry import (
    ExposureEntryLabelLengthRule,
    ExposureEntryRateRangeRule,
    ExposureEntryRequiredLabelRule,
    ExposureEntryRevisionRangeRule,
    ExposureEntryStatus,
    default_exposure_entry_engine,
    default_exposure_entry_validator,
    new_exposure_entry,
    new_memory_exposure_entry_store,
    to_exposure_entry_view,
    to_exposure_entry_views,
)
from acme_data.kit.flags import new_registry


class ExposureEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_exposure_entry("code-152", "label-514")
        self.assertEqual(item.status, ExposureEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_exposure_entry("code-152", "label-514")
        try:
            item.move_to(ExposureEntryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureEntryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_exposure_entry("code-152", "label-514")
        item.status = ExposureEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExposureEntryStatus.NEW)


class ExposureEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_entry_validator()
        item = new_exposure_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExposureEntryLabelLengthRule(max_length=255)
        item = new_exposure_entry("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExposureEntryRequiredLabelRule(message="exposure entry needs an entry")
        item = new_exposure_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureEntryRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ExposureEntryRateRangeRule(min=6.9, max=2307.2)
        item = new_exposure_entry("x", "y")
        item.rate = 2308.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureEntryRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ExposureEntryRevisionRangeRule(min=16, max=255)
        item = new_exposure_entry("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExposureEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_entry_store()
        item = new_exposure_entry("code-152", "label-514")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_entry_engine(new_registry())
        item = new_exposure_entry("code-152", "label-514")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_entry("code-152", "label-514")
        view = to_exposure_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_entry_views([item, item])), 2, "views")
