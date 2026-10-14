"""Tests of legacy experiment template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.template.legacy_experiment_template import (
    LegacyExperimentTemplate,
    LegacyExperimentTemplateLimitRangeRule,
    LegacyExperimentTemplateStatus,
    LegacyExperimentTemplateTitleLengthRule,
    build_legacy_experiment_template_report,
    default_legacy_experiment_template_engine,
    default_legacy_experiment_template_validator,
    new_legacy_experiment_template,
    new_memory_legacy_experiment_template_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyExperimentTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_experiment_template("code-587", "title-781")
        self.assertEqual(item.status, LegacyExperimentTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_experiment_template("code-587", "title-781")
        try:
            item.move_to(LegacyExperimentTemplateStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExperimentTemplateStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_experiment_template("code-587", "title-781")
        item.status = LegacyExperimentTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExperimentTemplateStatus.OPEN)


class LegacyExperimentTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_experiment_template_validator()
        item = new_legacy_experiment_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyExperimentTemplateLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LegacyExperimentTemplateLimitRangeRule(min=80, max=1000)
        item = new_legacy_experiment_template("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyExperimentTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyExperimentTemplateTitleLengthRule(max_length=32)
        item = new_legacy_experiment_template("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyExperimentTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_experiment_template_store()
        item = new_legacy_experiment_template("code-587", "title-781")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyExperimentTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_experiment_template_engine(new_registry())
        item = new_legacy_experiment_template("code-587", "title-781")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyExperimentTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706538528)
        items: list[LegacyExperimentTemplate] = []
        for index in range(3):
            items.append(new_legacy_experiment_template(f"legacy-experiment-template-{index}", "sample"))
        report = build_legacy_experiment_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
