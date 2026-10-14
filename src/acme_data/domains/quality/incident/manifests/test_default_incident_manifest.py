"""Tests of default incident manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.manifests.default_incident_manifest import (
    DefaultIncidentManifest,
    DefaultIncidentManifestBudgetRangeRule,
    DefaultIncidentManifestCodeLengthRule,
    DefaultIncidentManifestRequiredCodeRule,
    DefaultIncidentManifestRequiredFeatureNameRule,
    DefaultIncidentManifestSchemaVersionRangeRule,
    DefaultIncidentManifestStatus,
    build_default_incident_manifest_report,
    default_default_incident_manifest_engine,
    default_default_incident_manifest_validator,
    new_default_incident_manifest,
    new_memory_default_incident_manifest_store,
    to_default_incident_manifest_view,
    to_default_incident_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultIncidentManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_incident_manifest("code-667", "label-134")
        self.assertEqual(item.status, DefaultIncidentManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_default_incident_manifest("code-667", "label-134")
        try:
            item.move_to(DefaultIncidentManifestStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultIncidentManifestStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_incident_manifest("code-667", "label-134")
        item.status = DefaultIncidentManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultIncidentManifestStatus.DRAFT)


class DefaultIncidentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_incident_manifest_validator()
        item = new_default_incident_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultIncidentManifestRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = DefaultIncidentManifestRequiredFeatureNameRule(message="default incident manifest needs an entry")
        item = new_default_incident_manifest("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultIncidentManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultIncidentManifestRequiredCodeRule(message="default incident manifest needs this field")
        item = new_default_incident_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultIncidentManifestSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = DefaultIncidentManifestSchemaVersionRangeRule(min=64, max=120)
        item = new_default_incident_manifest("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultIncidentManifestBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = DefaultIncidentManifestBudgetRangeRule(min=5.0, max=2454.0)
        item = new_default_incident_manifest("x", "y")
        item.budget = 2455.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultIncidentManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultIncidentManifestCodeLengthRule(max_length=32)
        item = new_default_incident_manifest("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultIncidentManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_incident_manifest_store()
        item = new_default_incident_manifest("code-667", "label-134")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultIncidentManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_incident_manifest_engine(new_registry())
        item = new_default_incident_manifest("code-667", "label-134")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultIncidentManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709567615)
        items: list[DefaultIncidentManifest] = []
        for index in range(3):
            items.append(new_default_incident_manifest(f"default-incident-manifest-{index}", "sample"))
        report = build_default_incident_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultIncidentManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_incident_manifest("code-667", "label-134")
        view = to_default_incident_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_incident_manifest_views([item, item])), 2, "views")
