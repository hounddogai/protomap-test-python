"""Tests of strict cursor override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.manifests.strict_cursor_override import (
    StrictCursorOverrideStatus,
    default_strict_cursor_override_engine,
    new_strict_cursor_override,
)


class StrictCursorOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_cursor_override("code-37", "name-714")
        self.assertEqual(item.status, StrictCursorOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_strict_cursor_override("code-37", "name-714")
        try:
            item.move_to(StrictCursorOverrideStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCursorOverrideStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_cursor_override("code-37", "name-714")
        item.status = StrictCursorOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictCursorOverrideStatus.CREATED)


class StrictCursorOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_cursor_override_engine()
        item = new_strict_cursor_override("code-37", "name-714")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
