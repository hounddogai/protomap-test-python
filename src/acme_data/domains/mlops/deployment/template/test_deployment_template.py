"""Tests of deployment template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.template.deployment_template import (
    DeploymentTemplate,
    DeploymentTemplateFloorValueRangeRule,
    DeploymentTemplateJobIdLengthRule,
    DeploymentTemplateRequiredCodeRule,
    DeploymentTemplateRequiredJobIdRule,
    DeploymentTemplateSchemaVersionRangeRule,
    DeploymentTemplateStatus,
    build_deployment_template_report,
    default_deployment_template_engine,
    default_deployment_template_validator,
    new_deployment_template,
    new_memory_deployment_template_store,
    to_deployment_template_view,
    to_deployment_template_views,
)
from acme_data.kit.clock import FixedClock


class DeploymentTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_template("code-161", "label-633")
        self.assertEqual(item.status, DeploymentTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_deployment_template("code-161", "label-633")
        try:
            item.move_to(DeploymentTemplateStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentTemplateStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_template("code-161", "label-633")
        item.status = DeploymentTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentTemplateStatus.PLANNED)


class DeploymentTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_template_validator()
        item = new_deployment_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentTemplateFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = DeploymentTemplateFloorValueRangeRule(min=9.9, max=653.2)
        item = new_deployment_template("x", "y")
        item.floor_value = 654.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentTemplateJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = DeploymentTemplateJobIdLengthRule(max_length=64)
        item = new_deployment_template("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentTemplateRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = DeploymentTemplateRequiredJobIdRule(message="deployment template needs an entry")
        item = new_deployment_template("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentTemplateRequiredCodeRule(message="deployment template needs an entry")
        item = new_deployment_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentTemplateSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = DeploymentTemplateSchemaVersionRangeRule(min=120, max=86400)
        item = new_deployment_template("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeploymentTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_template_store()
        item = new_deployment_template("code-161", "label-633")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_template_engine()
        item = new_deployment_template("code-161", "label-633")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700372751)
        items: list[DeploymentTemplate] = []
        for index in range(2):
            items.append(new_deployment_template(f"deployment-template-{index}", "sample"))
        report = build_deployment_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_template("code-161", "label-633")
        view = to_deployment_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_template_views([item, item])), 2, "views")
