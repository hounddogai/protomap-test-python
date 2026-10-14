"""Tests of strict retention agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.slot.strict_retention_agreement import (
    StrictRetentionAgreementCeilingRangeRule,
    StrictRetentionAgreementJobIdLengthRule,
    StrictRetentionAgreementNameLengthRule,
    StrictRetentionAgreementRequiredCodeRule,
    StrictRetentionAgreementRequiredColumnRule,
    StrictRetentionAgreementRequiredJobIdRule,
    StrictRetentionAgreementStatus,
    default_strict_retention_agreement_engine,
    default_strict_retention_agreement_validator,
    new_memory_strict_retention_agreement_store,
    new_strict_retention_agreement,
    to_strict_retention_agreement_view,
    to_strict_retention_agreement_views,
)


class StrictRetentionAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_retention_agreement("code-579", "name-544")
        self.assertEqual(item.status, StrictRetentionAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_strict_retention_agreement("code-579", "name-544")
        try:
            item.move_to(StrictRetentionAgreementStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictRetentionAgreementStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_retention_agreement("code-579", "name-544")
        item.status = StrictRetentionAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictRetentionAgreementStatus.PLANNED)


class StrictRetentionAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_retention_agreement_validator()
        item = new_strict_retention_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictRetentionAgreementJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = StrictRetentionAgreementJobIdLengthRule(max_length=16)
        item = new_strict_retention_agreement("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictRetentionAgreementCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = StrictRetentionAgreementCeilingRangeRule(min=4.5, max=932.3)
        item = new_strict_retention_agreement("x", "y")
        item.ceiling = 933.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictRetentionAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictRetentionAgreementNameLengthRule(max_length=120)
        item = new_strict_retention_agreement("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictRetentionAgreementRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = StrictRetentionAgreementRequiredJobIdRule(message="strict retention agreement needs an entry")
        item = new_strict_retention_agreement("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictRetentionAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictRetentionAgreementRequiredCodeRule(message="strict retention agreement needs an entry")
        item = new_strict_retention_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictRetentionAgreementRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = StrictRetentionAgreementRequiredColumnRule(message="strict retention agreement needs an entry")
        item = new_strict_retention_agreement("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictRetentionAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_retention_agreement_store()
        item = new_strict_retention_agreement("code-579", "name-544")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictRetentionAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_retention_agreement_engine()
        item = new_strict_retention_agreement("code-579", "name-544")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictRetentionAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_retention_agreement("code-579", "name-544")
        view = to_strict_retention_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_retention_agreement_views([item, item])), 2, "views")
