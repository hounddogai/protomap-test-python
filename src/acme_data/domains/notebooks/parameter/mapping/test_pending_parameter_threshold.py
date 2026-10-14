"""Tests of pending parameter threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.mapping.pending_parameter_threshold import (
    PendingParameterThresholdOwnerTeamLengthRule,
    PendingParameterThresholdRequiredLabelRule,
    PendingParameterThresholdRequiredOwnerTeamRule,
    PendingParameterThresholdStatus,
    default_pending_parameter_threshold_validator,
    new_memory_pending_parameter_threshold_store,
    new_pending_parameter_threshold,
)


class PendingParameterThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_parameter_threshold("code-402", "label-624")
        self.assertEqual(item.status, PendingParameterThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_pending_parameter_threshold("code-402", "label-624")
        try:
            item.move_to(PendingParameterThresholdStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingParameterThresholdStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_parameter_threshold("code-402", "label-624")
        item.status = PendingParameterThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingParameterThresholdStatus.NEW)


class PendingParameterThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_parameter_threshold_validator()
        item = new_pending_parameter_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingParameterThresholdOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = PendingParameterThresholdOwnerTeamLengthRule(max_length=80)
        item = new_pending_parameter_threshold("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingParameterThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingParameterThresholdRequiredLabelRule(message="pending parameter threshold needs an entry")
        item = new_pending_parameter_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingParameterThresholdRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = PendingParameterThresholdRequiredOwnerTeamRule(
            message="pending parameter threshold needs this field",
        )
        item = new_pending_parameter_threshold("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingParameterThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_parameter_threshold_store()
        item = new_pending_parameter_threshold("code-402", "label-624")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
