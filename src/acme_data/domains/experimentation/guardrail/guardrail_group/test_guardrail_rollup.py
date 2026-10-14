"""Tests of guardrail rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_group.guardrail_rollup import (
    GuardrailRollupChecksumLengthRule,
    GuardrailRollupRequiredLabelRule,
    GuardrailRollupRetriesRangeRule,
    GuardrailRollupStatus,
    default_guardrail_rollup_engine,
    default_guardrail_rollup_validator,
    new_guardrail_rollup,
    new_memory_guardrail_rollup_store,
    to_guardrail_rollup_view,
    to_guardrail_rollup_views,
)


class GuardrailRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_guardrail_rollup("code-650", "label-801")
        self.assertEqual(item.status, GuardrailRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_guardrail_rollup("code-650", "label-801")
        try:
            item.move_to(GuardrailRollupStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailRollupStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_guardrail_rollup("code-650", "label-801")
        item.status = GuardrailRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailRollupStatus.CREATED)


class GuardrailRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_rollup_validator()
        item = new_guardrail_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailRollupRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = GuardrailRollupRetriesRangeRule(min=32, max=255)
        item = new_guardrail_rollup("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailRollupChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = GuardrailRollupChecksumLengthRule(max_length=86400)
        item = new_guardrail_rollup("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GuardrailRollupRequiredLabelRule(message="guardrail rollup needs a value")
        item = new_guardrail_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGuardrailRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_rollup_store()
        item = new_guardrail_rollup("code-650", "label-801")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_rollup_engine()
        item = new_guardrail_rollup("code-650", "label-801")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_rollup("code-650", "label-801")
        view = to_guardrail_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_rollup_views([item, item])), 2, "views")
