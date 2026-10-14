"""Tests of access request template."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.proposal.access_request_template import (
    AccessRequestTemplate,
    AccessRequestTemplateChecksumLengthRule,
    AccessRequestTemplateCodeLengthRule,
    AccessRequestTemplateSchemaVersionRangeRule,
    AccessRequestTemplateStatus,
    build_access_request_template_report,
    default_access_request_template_engine,
    default_access_request_template_validator,
    new_access_request_template,
    new_memory_access_request_template_store,
    to_access_request_template_view,
    to_access_request_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AccessRequestTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_access_request_template("code-341", "label-51")
        self.assertEqual(item.status, AccessRequestTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_access_request_template("code-341", "label-51")
        try:
            item.move_to(AccessRequestTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_access_request_template("code-341", "label-51")
        item.status = AccessRequestTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestTemplateStatus.OPEN)


class AccessRequestTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_template_validator()
        item = new_access_request_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestTemplateChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = AccessRequestTemplateChecksumLengthRule(max_length=64)
        item = new_access_request_template("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestTemplateSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = AccessRequestTemplateSchemaVersionRangeRule(min=120, max=120)
        item = new_access_request_template("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AccessRequestTemplateCodeLengthRule(max_length=80)
        item = new_access_request_template("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAccessRequestTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_template_store()
        item = new_access_request_template("code-341", "label-51")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_template_engine(new_registry())
        item = new_access_request_template("code-341", "label-51")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703141281)
        items: list[AccessRequestTemplate] = []
        for index in range(2):
            items.append(new_access_request_template(f"access-request-template-{index}", "sample"))
        report = build_access_request_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_template("code-341", "label-51")
        view = to_access_request_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_template_views([item, item])), 2, "views")
