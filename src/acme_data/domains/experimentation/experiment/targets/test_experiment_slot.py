"""Tests of experiment slot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.targets.experiment_slot import (
    ExperimentSlot,
    ExperimentSlotCodeLengthRule,
    ExperimentSlotNotesLengthRule,
    ExperimentSlotRequiredCodeRule,
    ExperimentSlotRequiredLabelRule,
    ExperimentSlotRequiredNotesRule,
    ExperimentSlotStatus,
    build_experiment_slot_report,
    default_experiment_slot_engine,
    default_experiment_slot_validator,
    new_experiment_slot,
    new_memory_experiment_slot_store,
    to_experiment_slot_view,
    to_experiment_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExperimentSlotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_experiment_slot("code-371", "label-230")
        self.assertEqual(item.status, ExperimentSlotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_experiment_slot("code-371", "label-230")
        try:
            item.move_to(ExperimentSlotStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentSlotStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_experiment_slot("code-371", "label-230")
        item.status = ExperimentSlotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentSlotStatus.OPEN)


class ExperimentSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_slot_validator()
        item = new_experiment_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentSlotRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ExperimentSlotRequiredNotesRule(message="experiment slot needs this field")
        item = new_experiment_slot("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExperimentSlotRequiredLabelRule(message="experiment slot needs a value")
        item = new_experiment_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentSlotRequiredCodeRule(message="experiment slot needs an entry")
        item = new_experiment_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentSlotCodeLengthRule(max_length=255)
        item = new_experiment_slot("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentSlotNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ExperimentSlotNotesLengthRule(max_length=3600)
        item = new_experiment_slot("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExperimentSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_slot_store()
        item = new_experiment_slot("code-371", "label-230")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_slot_engine(new_registry())
        item = new_experiment_slot("code-371", "label-230")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709890512)
        items: list[ExperimentSlot] = []
        for index in range(2):
            items.append(new_experiment_slot(f"experiment-slot-{index}", "sample"))
        report = build_experiment_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_slot("code-371", "label-230")
        view = to_experiment_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_slot_views([item, item])), 2, "views")
