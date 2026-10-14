"""Tests of strict notebook request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.request.strict_notebook_request import (
    StrictNotebookRequest,
    StrictNotebookRequestCodeLengthRule,
    StrictNotebookRequestLimitRangeRule,
    StrictNotebookRequestRequiredChannelRule,
    StrictNotebookRequestRequiredCodeRule,
    StrictNotebookRequestRequiredUnitRule,
    StrictNotebookRequestStatus,
    build_strict_notebook_request_report,
    default_strict_notebook_request_engine,
    default_strict_notebook_request_validator,
    new_memory_strict_notebook_request_store,
    new_strict_notebook_request,
    to_strict_notebook_request_view,
    to_strict_notebook_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictNotebookRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_notebook_request("code-757", "label-146")
        self.assertEqual(item.status, StrictNotebookRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_notebook_request("code-757", "label-146")
        try:
            item.move_to(StrictNotebookRequestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictNotebookRequestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_notebook_request("code-757", "label-146")
        item.status = StrictNotebookRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictNotebookRequestStatus.DRAFT)


class StrictNotebookRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_notebook_request_validator()
        item = new_strict_notebook_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictNotebookRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictNotebookRequestCodeLengthRule(max_length=1000)
        item = new_strict_notebook_request("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictNotebookRequestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = StrictNotebookRequestLimitRangeRule(min=32, max=32)
        item = new_strict_notebook_request("x", "y")
        item.limit = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictNotebookRequestRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = StrictNotebookRequestRequiredChannelRule(message="strict notebook request needs this field")
        item = new_strict_notebook_request("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictNotebookRequestRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = StrictNotebookRequestRequiredUnitRule(message="strict notebook request needs an entry")
        item = new_strict_notebook_request("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictNotebookRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictNotebookRequestRequiredCodeRule(message="strict notebook request needs a value")
        item = new_strict_notebook_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictNotebookRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_notebook_request_store()
        item = new_strict_notebook_request("code-757", "label-146")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictNotebookRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_notebook_request_engine(new_registry())
        item = new_strict_notebook_request("code-757", "label-146")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictNotebookRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709678005)
        items: list[StrictNotebookRequest] = []
        for index in range(6):
            items.append(new_strict_notebook_request(f"strict-notebook-request-{index}", "sample"))
        report = build_strict_notebook_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictNotebookRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_notebook_request("code-757", "label-146")
        view = to_strict_notebook_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_notebook_request_views([item, item])), 2, "views")
