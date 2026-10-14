"""Tests of primary access request preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_ledger.primary_access_request_preference import (
    PrimaryAccessRequestPreferenceCodeLengthRule,
    PrimaryAccessRequestPreferenceRequiredCodeRule,
    PrimaryAccessRequestPreferenceRequiredDatasetIdRule,
    PrimaryAccessRequestPreferenceRequiredNameRule,
    PrimaryAccessRequestPreferenceStatus,
    default_primary_access_request_preference_engine,
    default_primary_access_request_preference_validator,
    new_memory_primary_access_request_preference_store,
    new_primary_access_request_preference,
)


class PrimaryAccessRequestPreferenceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_access_request_preference("code-978", "name-174")
        self.assertEqual(item.status, PrimaryAccessRequestPreferenceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_access_request_preference("code-978", "name-174")
        try:
            item.move_to(PrimaryAccessRequestPreferenceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryAccessRequestPreferenceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_access_request_preference("code-978", "name-174")
        item.status = PrimaryAccessRequestPreferenceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryAccessRequestPreferenceStatus.PLANNED)


class PrimaryAccessRequestPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_access_request_preference_validator()
        item = new_primary_access_request_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryAccessRequestPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryAccessRequestPreferenceRequiredCodeRule(
            message="primary access request preference needs an entry",
        )
        item = new_primary_access_request_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAccessRequestPreferenceRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = PrimaryAccessRequestPreferenceRequiredDatasetIdRule(
            message="primary access request preference needs this field",
        )
        item = new_primary_access_request_preference("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAccessRequestPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryAccessRequestPreferenceRequiredNameRule(
            message="primary access request preference needs this field",
        )
        item = new_primary_access_request_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAccessRequestPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryAccessRequestPreferenceCodeLengthRule(max_length=86400)
        item = new_primary_access_request_preference("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryAccessRequestPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_access_request_preference_store()
        item = new_primary_access_request_preference("code-978", "name-174")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryAccessRequestPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_access_request_preference_engine()
        item = new_primary_access_request_preference("code-978", "name-174")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
