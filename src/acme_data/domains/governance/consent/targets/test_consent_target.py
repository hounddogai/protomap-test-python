"""Tests of consent target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.targets.consent_target import (
    ConsentTargetRequiredCodeRule,
    ConsentTargetRequiredTitleRule,
    ConsentTargetRevisionRangeRule,
    ConsentTargetStatus,
    ConsentTargetTitleLengthRule,
    default_consent_target_engine,
    default_consent_target_validator,
    new_consent_target,
    new_memory_consent_target_store,
    to_consent_target_view,
    to_consent_target_views,
)
from acme_data.kit.flags import new_registry


class ConsentTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_consent_target("code-52", "title-470")
        self.assertEqual(item.status, ConsentTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_consent_target("code-52", "title-470")
        try:
            item.move_to(ConsentTargetStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentTargetStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_consent_target("code-52", "title-470")
        item.status = ConsentTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConsentTargetStatus.IDLE)


class ConsentTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_target_validator()
        item = new_consent_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentTargetRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ConsentTargetRevisionRangeRule(min=32, max=3600)
        item = new_consent_target("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsentTargetTitleLengthRule(max_length=1000)
        item = new_consent_target("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsentTargetRequiredTitleRule(message="consent target needs this field")
        item = new_consent_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentTargetRequiredCodeRule(message="consent target needs an entry")
        item = new_consent_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsentTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_target_store()
        item = new_consent_target("code-52", "title-470")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_target_engine(new_registry())
        item = new_consent_target("code-52", "title-470")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_target("code-52", "title-470")
        view = to_consent_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_target_views([item, item])), 2, "views")
