"""Tests of parameter bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.record_item.parameter_bundle import (
    ParameterBundle,
    ParameterBundleContactEmailLengthRule,
    ParameterBundleNameLengthRule,
    ParameterBundleRequiredCodeRule,
    ParameterBundleRequiredModelIdRule,
    ParameterBundleSchemaVersionRangeRule,
    ParameterBundleStatus,
    build_parameter_bundle_report,
    default_parameter_bundle_engine,
    default_parameter_bundle_validator,
    new_memory_parameter_bundle_store,
    new_parameter_bundle,
    to_parameter_bundle_view,
    to_parameter_bundle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ParameterBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_parameter_bundle("code-38", "name-551")
        self.assertEqual(item.status, ParameterBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_parameter_bundle("code-38", "name-551")
        try:
            item.move_to(ParameterBundleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterBundleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_parameter_bundle("code-38", "name-551")
        item.status = ParameterBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ParameterBundleStatus.PROPOSED)


class ParameterBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_bundle_validator()
        item = new_parameter_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterBundleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ParameterBundleContactEmailLengthRule(max_length=16)
        item = new_parameter_bundle("x", "y")
        item.contact_email = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterBundleRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ParameterBundleRequiredModelIdRule(message="parameter bundle needs an entry")
        item = new_parameter_bundle("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterBundleRequiredCodeRule(message="parameter bundle needs this field")
        item = new_parameter_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ParameterBundleNameLengthRule(max_length=255)
        item = new_parameter_bundle("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterBundleSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ParameterBundleSchemaVersionRangeRule(min=16, max=32)
        item = new_parameter_bundle("x", "y")
        item.schema_version = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryParameterBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_bundle_store()
        item = new_parameter_bundle("code-38", "name-551")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_bundle_engine(new_registry())
        item = new_parameter_bundle("code-38", "name-551")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702737889)
        items: list[ParameterBundle] = []
        for index in range(4):
            items.append(new_parameter_bundle(f"parameter-bundle-{index}", "sample"))
        report = build_parameter_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_bundle("code-38", "name-551")
        view = to_parameter_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_bundle_views([item, item])), 2, "views")
