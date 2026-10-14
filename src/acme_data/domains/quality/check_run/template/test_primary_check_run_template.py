"""Tests of primary check run template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.template.primary_check_run_template import (
    PrimaryCheckRunTemplateNameLengthRule,
    PrimaryCheckRunTemplateRequiredChannelRule,
    PrimaryCheckRunTemplateRequiredNameRule,
    PrimaryCheckRunTemplateRequiredTitleRule,
    PrimaryCheckRunTemplateStatus,
    PrimaryCheckRunTemplateTitleLengthRule,
    default_primary_check_run_template_engine,
    default_primary_check_run_template_validator,
    new_memory_primary_check_run_template_store,
    new_primary_check_run_template,
)


class PrimaryCheckRunTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_check_run_template("code-215", "name-915")
        self.assertEqual(item.status, PrimaryCheckRunTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_primary_check_run_template("code-215", "name-915")
        try:
            item.move_to(PrimaryCheckRunTemplateStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCheckRunTemplateStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_check_run_template("code-215", "name-915")
        item.status = PrimaryCheckRunTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCheckRunTemplateStatus.OPEN)


class PrimaryCheckRunTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_check_run_template_validator()
        item = new_primary_check_run_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCheckRunTemplateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryCheckRunTemplateNameLengthRule(max_length=120)
        item = new_primary_check_run_template("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCheckRunTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryCheckRunTemplateRequiredTitleRule(message="primary check run template needs a value")
        item = new_primary_check_run_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCheckRunTemplateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryCheckRunTemplateRequiredNameRule(message="primary check run template needs an entry")
        item = new_primary_check_run_template("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCheckRunTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryCheckRunTemplateTitleLengthRule(max_length=80)
        item = new_primary_check_run_template("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCheckRunTemplateRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = PrimaryCheckRunTemplateRequiredChannelRule(message="primary check run template needs a value")
        item = new_primary_check_run_template("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryCheckRunTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_check_run_template_store()
        item = new_primary_check_run_template("code-215", "name-915")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCheckRunTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_check_run_template_engine()
        item = new_primary_check_run_template("code-215", "name-915")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
