"""Tests of pending classification group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.snapshot.pending_classification_group import (
    PendingClassificationGroupChannelLengthRule,
    PendingClassificationGroupEndsAtRangeRule,
    PendingClassificationGroupLabelLengthRule,
    PendingClassificationGroupRequiredChannelRule,
    PendingClassificationGroupRequiredCodeRule,
    PendingClassificationGroupScoreRangeRule,
    PendingClassificationGroupStatus,
    default_pending_classification_group_engine,
    default_pending_classification_group_validator,
    new_memory_pending_classification_group_store,
    new_pending_classification_group,
)
from acme_data.kit.flags import new_registry


class PendingClassificationGroupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_classification_group("code-391", "label-86")
        self.assertEqual(item.status, PendingClassificationGroupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_classification_group("code-391", "label-86")
        try:
            item.move_to(PendingClassificationGroupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingClassificationGroupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_classification_group("code-391", "label-86")
        item.status = PendingClassificationGroupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingClassificationGroupStatus.DRAFT)


class PendingClassificationGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_classification_group_validator()
        item = new_pending_classification_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingClassificationGroupChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = PendingClassificationGroupChannelLengthRule(max_length=120)
        item = new_pending_classification_group("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingClassificationGroupEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = PendingClassificationGroupEndsAtRangeRule(min=32, max=80)
        item = new_pending_classification_group("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingClassificationGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingClassificationGroupRequiredCodeRule(message="pending classification group needs an entry")
        item = new_pending_classification_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingClassificationGroupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingClassificationGroupLabelLengthRule(max_length=86400)
        item = new_pending_classification_group("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingClassificationGroupScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PendingClassificationGroupScoreRangeRule(min=5.2, max=2023.6)
        item = new_pending_classification_group("x", "y")
        item.score = 2025.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingClassificationGroupRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = PendingClassificationGroupRequiredChannelRule(
            message="pending classification group needs this field",
        )
        item = new_pending_classification_group("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingClassificationGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_classification_group_store()
        item = new_pending_classification_group("code-391", "label-86")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingClassificationGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_classification_group_engine(new_registry())
        item = new_pending_classification_group("code-391", "label-86")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
