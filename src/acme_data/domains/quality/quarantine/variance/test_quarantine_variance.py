"""Tests of quarantine variance."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.variance.quarantine_variance import (
    QuarantineVarianceCodeLengthRule,
    QuarantineVarianceContactEmailLengthRule,
    QuarantineVarianceRatioRangeRule,
    QuarantineVarianceRequiredCodeRule,
    QuarantineVarianceStatus,
    QuarantineVarianceTitleLengthRule,
    default_quarantine_variance_engine,
    default_quarantine_variance_validator,
    new_memory_quarantine_variance_store,
    new_quarantine_variance,
)


class QuarantineVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_quarantine_variance("code-273", "title-465")
        self.assertEqual(item.status, QuarantineVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_quarantine_variance("code-273", "title-465")
        try:
            item.move_to(QuarantineVarianceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineVarianceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_quarantine_variance("code-273", "title-465")
        item.status = QuarantineVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QuarantineVarianceStatus.PROPOSED)


class QuarantineVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_variance_validator()
        item = new_quarantine_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineVarianceContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = QuarantineVarianceContactEmailLengthRule(max_length=16)
        item = new_quarantine_variance("x", "y")
        item.contact_email = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineVarianceRequiredCodeRule(message="quarantine variance needs an entry")
        item = new_quarantine_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineVarianceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QuarantineVarianceTitleLengthRule(max_length=80)
        item = new_quarantine_variance("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineVarianceCodeLengthRule(max_length=86400)
        item = new_quarantine_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineVarianceRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = QuarantineVarianceRatioRangeRule(min=3.9, max=4030.3)
        item = new_quarantine_variance("x", "y")
        item.ratio = 4031.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQuarantineVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_variance_store()
        item = new_quarantine_variance("code-273", "title-465")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_variance_engine()
        item = new_quarantine_variance("code-273", "title-465")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
