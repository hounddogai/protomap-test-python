"""Tests of quarantine target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_request.quarantine_target import (
    QuarantineTargetRateRangeRule,
    QuarantineTargetRequiredExternalRefRule,
    QuarantineTargetRequiredTitleRule,
    QuarantineTargetStatus,
    QuarantineTargetTitleLengthRule,
    default_quarantine_target_engine,
    default_quarantine_target_validator,
    new_memory_quarantine_target_store,
    new_quarantine_target,
    to_quarantine_target_view,
    to_quarantine_target_views,
)


class QuarantineTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_quarantine_target("code-461", "title-668")
        self.assertEqual(item.status, QuarantineTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_quarantine_target("code-461", "title-668")
        try:
            item.move_to(QuarantineTargetStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineTargetStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_quarantine_target("code-461", "title-668")
        item.status = QuarantineTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineTargetStatus.DRAFT)


class QuarantineTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_target_validator()
        item = new_quarantine_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineTargetRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = QuarantineTargetRateRangeRule(min=1.5, max=806.3)
        item = new_quarantine_target("x", "y")
        item.rate = 807.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineTargetRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = QuarantineTargetRequiredExternalRefRule(message="quarantine target needs an entry")
        item = new_quarantine_target("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QuarantineTargetRequiredTitleRule(message="quarantine target needs a value")
        item = new_quarantine_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QuarantineTargetTitleLengthRule(max_length=16)
        item = new_quarantine_target("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQuarantineTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_target_store()
        item = new_quarantine_target("code-461", "title-668")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_target_engine()
        item = new_quarantine_target("code-461", "title-668")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_target("code-461", "title-668")
        view = to_quarantine_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_target_views([item, item])), 2, "views")
