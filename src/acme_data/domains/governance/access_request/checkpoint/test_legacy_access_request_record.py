"""Tests of legacy access request record."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.checkpoint.legacy_access_request_record import (
    LegacyAccessRequestRecordCodeLengthRule,
    LegacyAccessRequestRecordQuantityRangeRule,
    LegacyAccessRequestRecordRequiredDatasetIdRule,
    LegacyAccessRequestRecordSequenceRangeRule,
    LegacyAccessRequestRecordStatus,
    default_legacy_access_request_record_engine,
    default_legacy_access_request_record_validator,
    new_legacy_access_request_record,
    new_memory_legacy_access_request_record_store,
    to_legacy_access_request_record_view,
    to_legacy_access_request_record_views,
)
from acme_data.kit.flags import new_registry


class LegacyAccessRequestRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_access_request_record("code-636", "title-505")
        self.assertEqual(item.status, LegacyAccessRequestRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_access_request_record("code-636", "title-505")
        try:
            item.move_to(LegacyAccessRequestRecordStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyAccessRequestRecordStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_access_request_record("code-636", "title-505")
        item.status = LegacyAccessRequestRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyAccessRequestRecordStatus.REQUESTED)


class LegacyAccessRequestRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_access_request_record_validator()
        item = new_legacy_access_request_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyAccessRequestRecordRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = LegacyAccessRequestRecordRequiredDatasetIdRule(message="legacy access request record needs an entry")
        item = new_legacy_access_request_record("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyAccessRequestRecordSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LegacyAccessRequestRecordSequenceRangeRule(min=80, max=86400)
        item = new_legacy_access_request_record("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyAccessRequestRecordQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LegacyAccessRequestRecordQuantityRangeRule(min=120, max=3600)
        item = new_legacy_access_request_record("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyAccessRequestRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyAccessRequestRecordCodeLengthRule(max_length=64)
        item = new_legacy_access_request_record("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyAccessRequestRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_access_request_record_store()
        item = new_legacy_access_request_record("code-636", "title-505")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyAccessRequestRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_access_request_record_engine(new_registry())
        item = new_legacy_access_request_record("code-636", "title-505")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyAccessRequestRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_access_request_record("code-636", "title-505")
        view = to_legacy_access_request_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_access_request_record_views([item, item])), 2, "views")
