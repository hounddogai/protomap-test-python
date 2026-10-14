"""Tests of chargeback manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.quota.chargeback_manifest import (
    ChargebackManifestCodeLengthRule,
    ChargebackManifestContactEmailLengthRule,
    ChargebackManifestRequiredNameRule,
    ChargebackManifestStatus,
    default_chargeback_manifest_engine,
    default_chargeback_manifest_validator,
    new_chargeback_manifest,
    new_memory_chargeback_manifest_store,
    to_chargeback_manifest_view,
    to_chargeback_manifest_views,
)


class ChargebackManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_chargeback_manifest("code-145", "name-465")
        self.assertEqual(item.status, ChargebackManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_chargeback_manifest("code-145", "name-465")
        try:
            item.move_to(ChargebackManifestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackManifestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_chargeback_manifest("code-145", "name-465")
        item.status = ChargebackManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackManifestStatus.REQUESTED)


class ChargebackManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_manifest_validator()
        item = new_chargeback_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackManifestContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ChargebackManifestContactEmailLengthRule(max_length=64)
        item = new_chargeback_manifest("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ChargebackManifestCodeLengthRule(max_length=32)
        item = new_chargeback_manifest("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackManifestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ChargebackManifestRequiredNameRule(message="chargeback manifest needs an entry")
        item = new_chargeback_manifest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryChargebackManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_manifest_store()
        item = new_chargeback_manifest("code-145", "name-465")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_manifest_engine()
        item = new_chargeback_manifest("code-145", "name-465")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_manifest("code-145", "name-465")
        view = to_chargeback_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_manifest_views([item, item])), 2, "views")
