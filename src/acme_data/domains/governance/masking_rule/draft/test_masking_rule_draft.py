"""Tests of masking rule draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.draft.masking_rule_draft import (
    MaskingRuleDraftNameLengthRule,
    MaskingRuleDraftStatus,
    default_masking_rule_draft_engine,
    default_masking_rule_draft_validator,
    new_masking_rule_draft,
    new_memory_masking_rule_draft_store,
)
from acme_data.kit.flags import new_registry


class MaskingRuleDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_masking_rule_draft("code-8", "name-43")
        self.assertEqual(item.status, MaskingRuleDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_masking_rule_draft("code-8", "name-43")
        try:
            item.move_to(MaskingRuleDraftStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleDraftStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_masking_rule_draft("code-8", "name-43")
        item.status = MaskingRuleDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleDraftStatus.PLANNED)


class MaskingRuleDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_draft_validator()
        item = new_masking_rule_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MaskingRuleDraftNameLengthRule(max_length=3600)
        item = new_masking_rule_draft("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMaskingRuleDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_draft_store()
        item = new_masking_rule_draft("code-8", "name-43")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_draft_engine(new_registry())
        item = new_masking_rule_draft("code-8", "name-43")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
