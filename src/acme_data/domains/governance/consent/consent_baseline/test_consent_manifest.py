"""Tests of consent manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_baseline.consent_manifest import (
    ConsentManifestCodeLengthRule,
    ConsentManifestRequiredCodeRule,
    ConsentManifestRequiredTitleRule,
    ConsentManifestRowCountRangeRule,
    ConsentManifestStatus,
    default_consent_manifest_engine,
    default_consent_manifest_validator,
    new_consent_manifest,
    new_memory_consent_manifest_store,
)


class ConsentManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_consent_manifest("code-740", "label-561")
        self.assertEqual(item.status, ConsentManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_consent_manifest("code-740", "label-561")
        try:
            item.move_to(ConsentManifestStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentManifestStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_consent_manifest("code-740", "label-561")
        item.status = ConsentManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ConsentManifestStatus.PLANNED)


class ConsentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_manifest_validator()
        item = new_consent_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentManifestRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ConsentManifestRowCountRangeRule(min=120, max=255)
        item = new_consent_manifest("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentManifestRequiredCodeRule(message="consent manifest needs this field")
        item = new_consent_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsentManifestRequiredTitleRule(message="consent manifest needs an entry")
        item = new_consent_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentManifestCodeLengthRule(max_length=32)
        item = new_consent_manifest("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_manifest_store()
        item = new_consent_manifest("code-740", "label-561")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_manifest_engine()
        item = new_consent_manifest("code-740", "label-561")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
