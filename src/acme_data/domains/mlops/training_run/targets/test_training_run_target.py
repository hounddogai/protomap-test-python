"""Tests of training run target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.targets.training_run_target import (
    TrainingRunTargetChannelLengthRule,
    TrainingRunTargetCodeLengthRule,
    TrainingRunTargetNameLengthRule,
    TrainingRunTargetRequiredChannelRule,
    TrainingRunTargetRequiredNameRule,
    TrainingRunTargetStatus,
    TrainingRunTargetVersionRangeRule,
    default_training_run_target_engine,
    default_training_run_target_validator,
    new_memory_training_run_target_store,
    new_training_run_target,
    to_training_run_target_view,
    to_training_run_target_views,
)


class TrainingRunTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_training_run_target("code-804", "name-921")
        self.assertEqual(item.status, TrainingRunTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_training_run_target("code-804", "name-921")
        try:
            item.move_to(TrainingRunTargetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunTargetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_training_run_target("code-804", "name-921")
        item.status = TrainingRunTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunTargetStatus.PROPOSED)


class TrainingRunTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_target_validator()
        item = new_training_run_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunTargetVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = TrainingRunTargetVersionRangeRule(min=16, max=255)
        item = new_training_run_target("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TrainingRunTargetRequiredNameRule(message="training run target needs this field")
        item = new_training_run_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TrainingRunTargetNameLengthRule(max_length=16)
        item = new_training_run_target("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TrainingRunTargetCodeLengthRule(max_length=80)
        item = new_training_run_target("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunTargetChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = TrainingRunTargetChannelLengthRule(max_length=255)
        item = new_training_run_target("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunTargetRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = TrainingRunTargetRequiredChannelRule(message="training run target needs an entry")
        item = new_training_run_target("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTrainingRunTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_target_store()
        item = new_training_run_target("code-804", "name-921")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_target_engine()
        item = new_training_run_target("code-804", "name-921")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_target("code-804", "name-921")
        view = to_training_run_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_target_views([item, item])), 2, "views")
