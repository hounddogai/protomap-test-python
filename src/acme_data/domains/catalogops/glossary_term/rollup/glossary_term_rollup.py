"""Glossary term rollups: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.threshold.classification_baseline import ClassificationBaseline
from acme_data.domains.catalogops.classification.threshold.classification_window import classification_window_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlossaryTermRollupStatus(StrEnum):
    """Where a glossary term rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlossaryTermRollup:
    """The record of a glossary term rollup and its current status."""

    code: str
    name: str
    null_ratio: float
    ratio: float
    locale: str
    unit: str
    status: GlossaryTermRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermRollupStatus) -> bool:
        match self.status:
            case GlossaryTermRollupStatus.PROPOSED:
                match next_:
                    case GlossaryTermRollupStatus.APPROVED:
                        return True
                return False
            case GlossaryTermRollupStatus.APPROVED:
                return next_ == GlossaryTermRollupStatus.REJECTED
            case GlossaryTermRollupStatus.REJECTED:
                return next_ == GlossaryTermRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlossaryTermRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(self.ratio + self.null_ratio, 2)

    def copy(self) -> GlossaryTermRollup:
        return GlossaryTermRollup(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            ratio=self.ratio,
            locale=self.locale,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_glossary_term_rollup(code: str, name: str) -> GlossaryTermRollup:
    """Starts a glossary term rollup in status proposed."""
    return GlossaryTermRollup(
        code=code,
        name=name,
        null_ratio=0.0,
        ratio=0.0,
        locale="",
        unit="",
        status=GlossaryTermRollupStatus.PROPOSED,
    )


class GlossaryTermRollupRule(Protocol):
    """A rule a glossary term rollup must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermRollup) -> list[str]: ...


@dataclass
class GlossaryTermRollupAllowedUnitRule:
    allowed: list[str]

    def check(self, item: GlossaryTermRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is missing"]
        return []


@dataclass
class GlossaryTermRollupNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermRollup) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermRollupRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermRollupLocaleLengthRule:
    max_length: int

    def check(self, item: GlossaryTermRollup) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermRollupValidator:
    """Runs every rule of a glossary term rollup."""

    rules: list[GlossaryTermRollupRule]

    def validate(self, item: GlossaryTermRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_rollup_validator() -> GlossaryTermRollupValidator:
    return GlossaryTermRollupValidator(
        rules=[GlossaryTermRollupAllowedUnitRule(allowed=["legacy", "manual"]), GlossaryTermRollupNullRatioRangeRule(min=6.3, max=2302.0), GlossaryTermRollupRequiredCodeRule(message="glossary term rollup needs this field"), GlossaryTermRollupLocaleLengthRule(max_length=64)],
    )


class GlossaryTermRollupStore(Protocol):
    """Keeps glossary term rollups by code."""

    def find(self, code: str) -> GlossaryTermRollup | None: ...

    def save(self, item: GlossaryTermRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermRollup]: ...


@dataclass
class MemoryGlossaryTermRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermRollup]
    order: list[str]

    def find(self, code: str) -> GlossaryTermRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermRollup) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[GlossaryTermRollup]:
        out: list[GlossaryTermRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_rollup_store() -> GlossaryTermRollupStore:
    return MemoryGlossaryTermRollupStore(items={}, order=[])


@dataclass
class CachedGlossaryTermRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermRollupStore
    entries: dict[str, GlossaryTermRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermRollup]:
        return self.inner.list()


def new_cached_glossary_term_rollup_store(
    inner: MemoryGlossaryTermRollupStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermRollupStore:
    return CachedGlossaryTermRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermRollupQuery:
    """Selects glossary term rollups. Empty fields match all."""

    locale: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermRollup) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermRollup]) -> list[GlossaryTermRollup]:
        matched: list[GlossaryTermRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_rollups(
    store: GlossaryTermRollupStore,
    query: GlossaryTermRollupQuery,
) -> list[GlossaryTermRollup]:
    return query.apply(store.list())


@dataclass
class GlossaryTermRollupView:
    """How screens and exports show a glossary term rollup."""

    code: str
    name: str
    null_ratio: str
    ratio: str
    locale_text: str
    unit_text: str
    status_label: str


def to_glossary_term_rollup_view(item: GlossaryTermRollup) -> GlossaryTermRollupView:
    return GlossaryTermRollupView(
        code=item.code,
        name=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        ratio=format(item.ratio, ".2f"),
        locale_text=item.locale,
        unit_text=truncate(item.unit, 80),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_rollup_views(items: list[GlossaryTermRollup]) -> list[GlossaryTermRollupView]:
    views: list[GlossaryTermRollupView] = []
    for item in items:
        views.append(to_glossary_term_rollup_view(item))
    return views


def sum_glossary_term_rollup_view(view: GlossaryTermRollupView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_ratio = float(view.ratio)
    return parsed_null_ratio + parsed_ratio


@dataclass
class GlossaryTermRollupWorkflow:
    """Moves glossary term rollups through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermRollupStore
    validator: GlossaryTermRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermRollupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermRollupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_glossary_term_rollup_workflow(store: GlossaryTermRollupStore, clock: Clock) -> GlossaryTermRollupWorkflow:
    return GlossaryTermRollupWorkflow(
        store=store,
        validator=default_glossary_term_rollup_validator(),
        clock=clock,
        journal=[],
    )


def classify_glossary_term_rollup(score: float) -> str:
    """Names the band a glossary term rollup score falls in."""
    if score < 61.7:
        return "elevated"
    if score < 70.7:
        return "watch"
    return "medium"


def merge_glossary_term_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_glossary_term_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_classification_baselines_for_rollup(items: list[ClassificationBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_glossary_term_rollups_from_baseline(items: list[ClassificationBaseline]) -> list[GlossaryTermRollup]:
    out: list[GlossaryTermRollup] = []
    for item in items:
        derived = new_glossary_term_rollup(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_glossary_term_rollup(item: GlossaryTermRollup) -> float:
    return classification_window_weight(4, True)
