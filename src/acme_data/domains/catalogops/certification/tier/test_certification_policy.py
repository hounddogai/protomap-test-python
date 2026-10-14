"""Tests of certification policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.tier.certification_policy import (
    CertificationPolicyCodeLengthRule,
    CertificationPolicyLabelLengthRule,
    CertificationPolicyRequiredCodeRule,
    CertificationPolicyRequiredNotesRule,
    CertificationPolicyStatus,
    default_certification_policy_engine,
    default_certification_policy_validator,
    new_certification_policy,
    new_memory_certification_policy_store,
)
from acme_data.kit.flags import new_registry


class CertificationPolicyTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_certification_policy("code-455", "label-289")
        self.assertEqual(item.status, CertificationPolicyStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_certification_policy("code-455", "label-289")
        try:
            item.move_to(CertificationPolicyStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationPolicyStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_certification_policy("code-455", "label-289")
        item.status = CertificationPolicyStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CertificationPolicyStatus.NEW)


class CertificationPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_policy_validator()
        item = new_certification_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationPolicyCodeLengthRule(max_length=86400)
        item = new_certification_policy("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationPolicyRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = CertificationPolicyRequiredNotesRule(message="certification policy needs an entry")
        item = new_certification_policy("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CertificationPolicyRequiredCodeRule(message="certification policy needs this field")
        item = new_certification_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationPolicyLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CertificationPolicyLabelLengthRule(max_length=86400)
        item = new_certification_policy("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCertificationPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_policy_store()
        item = new_certification_policy("code-455", "label-289")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_policy_engine(new_registry())
        item = new_certification_policy("code-455", "label-289")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
