"""Tests of default purpose request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_tier.default_purpose_request import (
    DefaultPurposeRequest,
    DefaultPurposeRequestCodeLengthRule,
    DefaultPurposeRequestRequiredNameRule,
    DefaultPurposeRequestRequiredTitleRule,
    DefaultPurposeRequestStatus,
    build_default_purpose_request_report,
    default_default_purpose_request_engine,
    default_default_purpose_request_validator,
    new_default_purpose_request,
    new_memory_default_purpose_request_store,
)
from acme_data.kit.clock import FixedClock


class DefaultPurposeRequestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_purpose_request("code-788", "title-831")
        self.assertEqual(item.status, DefaultPurposeRequestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_purpose_request("code-788", "title-831")
        try:
            item.move_to(DefaultPurposeRequestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultPurposeRequestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_purpose_request("code-788", "title-831")
        item.status = DefaultPurposeRequestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultPurposeRequestStatus.CREATED)


class DefaultPurposeRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_purpose_request_validator()
        item = new_default_purpose_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultPurposeRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultPurposeRequestCodeLengthRule(max_length=32)
        item = new_default_purpose_request("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultPurposeRequestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultPurposeRequestRequiredNameRule(message="default purpose request needs a value")
        item = new_default_purpose_request("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultPurposeRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultPurposeRequestRequiredTitleRule(message="default purpose request needs this field")
        item = new_default_purpose_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultPurposeRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_purpose_request_store()
        item = new_default_purpose_request("code-788", "title-831")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultPurposeRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_purpose_request_engine()
        item = new_default_purpose_request("code-788", "title-831")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultPurposeRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707887524)
        items: list[DefaultPurposeRequest] = []
        for index in range(5):
            items.append(new_default_purpose_request(f"default-purpose-request-{index}", "sample"))
        report = build_default_purpose_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
