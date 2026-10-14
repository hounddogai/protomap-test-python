"""Parameter profiles: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.override_item.strict_notebook_rule import (
    StrictNotebookRule,
    classify_strict_notebook_rule,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterProfileStatus(StrEnum):
    """Where a parameter profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ParameterProfile:
    """One parameter profile, with what the planners need to act on it."""

    code: str
    title: str
    amount: float
    batch_size: int
    null_ratio: float
    starts_at: int
    external_ref: str
    attributes: dict[str, str]
    minimum: float
    status: ParameterProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterProfileStatus) -> bool:
        match self.status:
            case ParameterProfileStatus.CREATED:
                match next_:
                    case ParameterProfileStatus.PUBLISHED:
                        return True
                return False
            case ParameterProfileStatus.VALIDATED:
                match next_:
                    case ParameterProfileStatus.PUBLISHED | ParameterProfileStatus.RETIRED:
                        return True
                return False
            case ParameterProfileStatus.PUBLISHED:
                return next_ == ParameterProfileStatus.RETIRED
        return False

    def move_to(self, next_: ParameterProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'parameter profile'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(self.amount + self.null_ratio, 2)

    def copy(self) -> ParameterProfile:
        return ParameterProfile(
            code=self.code,
            title=self.title,
            amount=self.amount,
            batch_size=self.batch_size,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            external_ref=self.external_ref,
            attributes=self.attributes,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_profile(code: str, title: str) -> ParameterProfile:
    """Starts a parameter profile in status created."""
    return ParameterProfile(
        code=code,
        title=title,
        amount=0.0,
        batch_size=0,
        null_ratio=0.0,
        starts_at=0,
        external_ref="",
        attributes={},
        minimum=0.0,
        status=ParameterProfileStatus.CREATED,
    )


class ParameterProfileRule(Protocol):
    """A rule a parameter profile must pass. Check returns its problems, or none."""

    def check(self, item: ParameterProfile) -> list[str]: ...


@dataclass
class ParameterProfileCodePrefixRule:
    prefix: str

    def check(self, item: ParameterProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterProfileRequiredTitleRule:
    message: str

    def check(self, item: ParameterProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterProfileAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: ParameterProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is stale"]
        return []


@dataclass
class ParameterProfileValidator:
    """Runs every rule of a parameter profile."""

    rules: list[ParameterProfileRule]

    def validate(self, item: ParameterProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_profile_validator() -> ParameterProfileValidator:
    return ParameterProfileValidator(
        rules=[ParameterProfileCodePrefixRule(prefix="OPS"), ParameterProfileRequiredTitleRule(message="parameter profile needs a value"), ParameterProfileAllowedExternalRefRule(allowed=["regional", "batched"])],
    )


class ParameterProfileStore(Protocol):
    """Keeps parameter profiles by code."""

    def find(self, code: str) -> ParameterProfile | None: ...

    def save(self, item: ParameterProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterProfile]: ...


@dataclass
class MemoryParameterProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterProfile]
    order: list[str]

    def find(self, code: str) -> ParameterProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterProfile) -> None:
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

    def list(self) -> list[ParameterProfile]:
        out: list[ParameterProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_profile_store() -> ParameterProfileStore:
    return MemoryParameterProfileStore(items={}, order=[])


@dataclass
class CachedParameterProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterProfileStore
    entries: dict[str, ParameterProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterProfile]:
        return self.inner.list()


def new_cached_parameter_profile_store(
    inner: MemoryParameterProfileStore,
    ttl: int,
    clock: Clock,
) -> ParameterProfileStore:
    return CachedParameterProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterProfileQuery:
    """Selects parameter profiles. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterProfile]) -> list[ParameterProfile]:
        matched: list[ParameterProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_profiles(store: ParameterProfileStore, query: ParameterProfileQuery) -> list[ParameterProfile]:
    return query.apply(store.list())


class ParameterProfileAdjuster(Protocol):
    """One step of the parameter profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterProfile, value: float) -> float: ...


@dataclass
class FlaggedParameterProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleParameterProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ParameterProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentParameterProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterProfileEngine:
    """Runs the parameter profile steps in order and keeps a trace of each."""

    steps: list[ParameterProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ParameterProfile) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_parameter_profile_engine(flags: Registry) -> ParameterProfileEngine:
    return ParameterProfileEngine(
        steps=[FlaggedParameterProfileAdjuster(flags=flags, flag="parameter-profile-lenient", percent=8.1), TitleParameterProfileAdjuster(factors={"south": 0.84}), PercentParameterProfileAdjuster(percent=-5.4)],
        trace=[],
        floor=4.1,
        ceiling=51755.2,
    )


@dataclass
class ParameterProfileView:
    """How screens and exports show a parameter profile."""

    code: str
    title: str
    amount_text: str
    batch_size: str
    null_ratio: str
    starts_at: str
    external_ref: str
    minimum: str
    status_label: str


def to_parameter_profile_view(item: ParameterProfile) -> ParameterProfileView:
    return ParameterProfileView(
        code=item.code,
        title=item.title,
        amount_text=format(item.amount, ".2f"),
        batch_size=str(item.batch_size),
        null_ratio=format(item.null_ratio, ".2f"),
        starts_at=str(item.starts_at),
        external_ref=truncate(item.external_ref, 80),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_profile_views(items: list[ParameterProfile]) -> list[ParameterProfileView]:
    views: list[ParameterProfileView] = []
    for item in items:
        views.append(to_parameter_profile_view(item))
    return views


def sum_parameter_profile_view(view: ParameterProfileView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_batch_size = int(view.batch_size)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_amount + float(parsed_batch_size) + parsed_null_ratio


@dataclass
class ParameterProfileReport:
    """Totals of parameter profiles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_parameter_profile_report(
    title: str,
    items: list[ParameterProfile],
    clock: Clock,
) -> ParameterProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ParameterProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterProfileManager:
    """Moves parameter profiles through their life cycle and keeps a journal of what it did."""

    store: ParameterProfileStore
    validator: ParameterProfileValidator
    clock: Clock
    journal: list[str]
    engine: ParameterProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterProfileStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterProfileStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter profile {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_parameter_profile_manager(
    store: ParameterProfileStore,
    clock: Clock,
    flags: Registry,
) -> ParameterProfileManager:
    return ParameterProfileManager(
        store=store,
        validator=default_parameter_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_profile_engine(flags),
    )


def parameter_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def parameter_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def parameter_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 228.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 228.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_notebook_rules_for_profile(items: list[StrictNotebookRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_parameter_profiles_from_rule(items: list[StrictNotebookRule]) -> list[ParameterProfile]:
    out: list[ParameterProfile] = []
    for item in items:
        derived = new_parameter_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_parameter_profile(item: ParameterProfile) -> str:
    return classify_strict_notebook_rule(item.adjusted_volume())
