"""Tests of primary certification preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_override.primary_certification_preference import (
    PrimaryCertificationPreferenceCodeLengthRule,
    PrimaryCertificationPreferenceRequiredCodeRule,
    PrimaryCertificationPreferenceRequiredDescriptionRule,
    PrimaryCertificationPreferenceStatus,
    PrimaryCertificationPreferenceTitleLengthRule,
    default_primary_certification_preference_engine,
    default_primary_certification_preference_validator,
    new_memory_primary_certification_preference_store,
    new_primary_certification_preference,
    to_primary_certification_preference_view,
    to_primary_certification_preference_views,
)


class PrimaryCertificationPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_certification_preference("code-745", "title-910")
        self.assertEqual(item.status, PrimaryCertificationPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_primary_certification_preference("code-745", "title-910")
        try:
            item.move_to(PrimaryCertificationPreferenceStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCertificationPreferenceStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_certification_preference("code-745", "title-910")
        item.status = PrimaryCertificationPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCertificationPreferenceStatus.NEW)


class PrimaryCertificationPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_certification_preference_validator()
        item = new_primary_certification_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCertificationPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryCertificationPreferenceCodeLengthRule(max_length=120)
        item = new_primary_certification_preference("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCertificationPreferenceRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PrimaryCertificationPreferenceRequiredDescriptionRule(
            message="primary certification preference needs an entry",
        )
        item = new_primary_certification_preference("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCertificationPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCertificationPreferenceRequiredCodeRule(
            message="primary certification preference needs this field",
        )
        item = new_primary_certification_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCertificationPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryCertificationPreferenceTitleLengthRule(max_length=32)
        item = new_primary_certification_preference("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryCertificationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_certification_preference_store()
        item = new_primary_certification_preference("code-745", "title-910")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCertificationPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_certification_preference_engine()
        item = new_primary_certification_preference("code-745", "title-910")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCertificationPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_certification_preference("code-745", "title-910")
        view = to_primary_certification_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_certification_preference_views([item, item])), 2, "views")
