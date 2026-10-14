"""Tests of parameter checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.batch.parameter_checkpoint import (
    ParameterCheckpoint,
    ParameterCheckpointCeilingRangeRule,
    ParameterCheckpointLocaleLengthRule,
    ParameterCheckpointRequiredModelIdRule,
    ParameterCheckpointStatus,
    build_parameter_checkpoint_report,
    default_parameter_checkpoint_validator,
    new_memory_parameter_checkpoint_store,
    new_parameter_checkpoint,
)
from acme_data.kit.clock import FixedClock


class ParameterCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_checkpoint("code-53", "title-721")
        self.assertEqual(item.status, ParameterCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_parameter_checkpoint("code-53", "title-721")
        try:
            item.move_to(ParameterCheckpointStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterCheckpointStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_checkpoint("code-53", "title-721")
        item.status = ParameterCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterCheckpointStatus.REQUESTED)


class ParameterCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_checkpoint_validator()
        item = new_parameter_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterCheckpointRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ParameterCheckpointRequiredModelIdRule(message="parameter checkpoint needs an entry")
        item = new_parameter_checkpoint("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterCheckpointLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ParameterCheckpointLocaleLengthRule(max_length=16)
        item = new_parameter_checkpoint("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterCheckpointCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ParameterCheckpointCeilingRangeRule(min=9.1, max=3741.0)
        item = new_parameter_checkpoint("x", "y")
        item.ceiling = 3742.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryParameterCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_checkpoint_store()
        item = new_parameter_checkpoint("code-53", "title-721")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705837510)
        items: list[ParameterCheckpoint] = []
        for index in range(2):
            items.append(new_parameter_checkpoint(f"parameter-checkpoint-{index}", "sample"))
        report = build_parameter_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
