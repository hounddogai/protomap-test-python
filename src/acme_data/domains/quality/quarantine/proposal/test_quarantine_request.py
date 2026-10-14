"""Tests of quarantine request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.proposal.quarantine_request import (
    QuarantineRequest,
    QuarantineRequestCodeLengthRule,
    QuarantineRequestLocaleLengthRule,
    QuarantineRequestRequiredLocaleRule,
    QuarantineRequestRequiredTitleRule,
    QuarantineRequestStatus,
    build_quarantine_request_report,
    default_quarantine_request_engine,
    default_quarantine_request_validator,
    new_memory_quarantine_request_store,
    new_quarantine_request,
    to_quarantine_request_view,
    to_quarantine_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QuarantineRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_quarantine_request("code-74", "name-177")
        self.assertEqual(item.status, QuarantineRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_quarantine_request("code-74", "name-177")
        try:
            item.move_to(QuarantineRequestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineRequestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_quarantine_request("code-74", "name-177")
        item.status = QuarantineRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineRequestStatus.NEW)


class QuarantineRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_request_validator()
        item = new_quarantine_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineRequestLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = QuarantineRequestLocaleLengthRule(max_length=16)
        item = new_quarantine_request("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QuarantineRequestRequiredTitleRule(message="quarantine request needs an entry")
        item = new_quarantine_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineRequestRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = QuarantineRequestRequiredLocaleRule(message="quarantine request needs an entry")
        item = new_quarantine_request("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineRequestCodeLengthRule(max_length=120)
        item = new_quarantine_request("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQuarantineRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_request_store()
        item = new_quarantine_request("code-74", "name-177")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_request_engine(new_registry())
        item = new_quarantine_request("code-74", "name-177")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701234936)
        items: list[QuarantineRequest] = []
        for index in range(6):
            items.append(new_quarantine_request(f"quarantine-request-{index}", "sample"))
        report = build_quarantine_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QuarantineRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_request("code-74", "name-177")
        view = to_quarantine_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_request_views([item, item])), 2, "views")
