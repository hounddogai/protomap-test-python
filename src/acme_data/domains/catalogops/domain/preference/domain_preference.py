"""Domain preferences: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.lenient_policy_preference.manual_tag_policy_request import (
    manual_tag_policy_request_bucket,
)
from acme_data.domains.catalogops.tag_policy.lenient_policy_preference.pending_tag_policy_preference import (
    PendingTagPolicyPreference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainPreferenceStatus(StrEnum):
    """Where a domain preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DomainPreference:
    """A domain preference as the domain team keeps it."""

    code: str
    title: str
    name: str
    capacity: int
    reviewer: str
    status: DomainPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DomainPreferenceStatus) -> bool:
        match self.status:
            case DomainPreferenceStatus.OPEN:
                return next_ == DomainPreferenceStatus.IN_REVIEW or next_ == DomainPreferenceStatus.RESOLVED
            case DomainPreferenceStatus.IN_REVIEW:
                return next_ == DomainPreferenceStatus.RESOLVED or next_ == DomainPreferenceStatus.ARCHIVED
            case DomainPreferenceStatus.RESOLVED:
                match next_:
                    case DomainPreferenceStatus.REOPENED | DomainPreferenceStatus.ARCHIVED:
                        return True
                return False
            case DomainPreferenceStatus.REOPENED:
                return next_ == DomainPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: DomainPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> DomainPreference:
        return DomainPreference(
            code=self.code,
            title=self.title,
            name=self.name,
            capacity=self.capacity,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_domain_preference(code: str, title: str) -> DomainPreference:
    """Starts a domain preference in status open."""
    return DomainPreference(
        code=code,
        title=title,
        name="",
        capacity=0,
        reviewer="",
        status=DomainPreferenceStatus.OPEN,
    )


class DomainPreferenceRule(Protocol):
    """A rule a domain preference must pass. Check returns its problems, or none."""

    def check(self, item: DomainPreference) -> list[str]: ...


@dataclass
class DomainPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: DomainPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: DomainPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainPreferenceRequiredTitleRule:
    message: str

    def check(self, item: DomainPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainPreferenceAllowedNameRule:
    allowed: list[str]

    def check(self, item: DomainPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class DomainPreferenceReviewerLengthRule:
    max_length: int

    def check(self, item: DomainPreference) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainPreferenceValidator:
    """Runs every rule of a domain preference."""

    rules: list[DomainPreferenceRule]

    def validate(self, item: DomainPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_preference_validator() -> DomainPreferenceValidator:
    return DomainPreferenceValidator(
        rules=[DomainPreferenceTitleLengthRule(max_length=86400), DomainPreferenceCodeLengthRule(max_length=64), DomainPreferenceRequiredTitleRule(message="domain preference needs a value"), DomainPreferenceAllowedNameRule(allowed=[]), DomainPreferenceReviewerLengthRule(max_length=255)],
    )


class DomainPreferenceStore(Protocol):
    """Keeps domain preferences by code."""

    def find(self, code: str) -> DomainPreference | None: ...

    def save(self, item: DomainPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainPreference]: ...


@dataclass
class MemoryDomainPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainPreference]
    order: list[str]

    def find(self, code: str) -> DomainPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainPreference) -> None:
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

    def list(self) -> list[DomainPreference]:
        out: list[DomainPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_preference_store() -> DomainPreferenceStore:
    return MemoryDomainPreferenceStore(items={}, order=[])


@dataclass
class CachedDomainPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainPreferenceStore
    entries: dict[str, DomainPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainPreference]:
        return self.inner.list()


def new_cached_domain_preference_store(
    inner: MemoryDomainPreferenceStore,
    ttl: int,
    clock: Clock,
) -> DomainPreferenceStore:
    return CachedDomainPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainPreferenceQuery:
    """Selects domain preferences. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainPreference]) -> list[DomainPreference]:
        matched: list[DomainPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_preferences(store: DomainPreferenceStore, query: DomainPreferenceQuery) -> list[DomainPreference]:
    return query.apply(store.list())


class DomainPreferenceStep(Protocol):
    """One step of the domain preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainPreference, value: float) -> float: ...


@dataclass
class FlaggedDomainPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDomainPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDomainPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDomainPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDomainPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDomainPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainPreferenceEngine:
    """Runs the domain preference steps in order and keeps a trace of each."""

    steps: list[DomainPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DomainPreference) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_domain_preference_engine(flags: Registry) -> DomainPreferenceEngine:
    return DomainPreferenceEngine(
        steps=[FlaggedDomainPreferenceAdjuster(flags=flags, flag="domain-preference-weighted", percent=-4.1), MinimumDomainPreferenceAdjuster(minimum=19.0), TieredDomainPreferenceAdjuster(bounds=[4900.0, 5668.0], rates=[1.14, 1.06]), CapDomainPreferenceAdjuster(cap=31749.0), RoundingDomainPreferenceAdjuster(step=0.1), PercentDomainPreferenceAdjuster(percent=9.1)],
        trace=[],
        floor=4.2,
        ceiling=95688.4,
    )


@dataclass
class DomainPreferenceView:
    """How screens and exports show a domain preference."""

    code_text: str
    title: str
    name: str
    capacity: str
    reviewer: str
    status_label: str


def to_domain_preference_view(item: DomainPreference) -> DomainPreferenceView:
    return DomainPreferenceView(
        code_text=item.code,
        title=truncate(item.title, 80),
        name=item.name,
        capacity=str(item.capacity),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_domain_preference_views(items: list[DomainPreference]) -> list[DomainPreferenceView]:
    views: list[DomainPreferenceView] = []
    for item in items:
        views.append(to_domain_preference_view(item))
    return views


def sum_domain_preference_view(view: DomainPreferenceView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class DomainPreferenceReport:
    """Totals of domain preferences by title."""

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


def build_domain_preference_report(
    title: str,
    items: list[DomainPreference],
    clock: Clock,
) -> DomainPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DomainPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DomainPreferenceDesk:
    """Moves domain preferences through their life cycle and keeps a journal of what it did."""

    store: DomainPreferenceStore
    validator: DomainPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: DomainPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainPreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainPreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain preference {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_domain_preference_desk(store: DomainPreferenceStore, clock: Clock, flags: Registry) -> DomainPreferenceDesk:
    return DomainPreferenceDesk(
        store=store,
        validator=default_domain_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_preference_engine(flags),
    )


def merge_domain_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_domain_preference(score: float) -> str:
    """Names the band a domain preference score falls in."""
    if score < 56.4:
        return "medium"
    if score < 67.8:
        return "elevated"
    if score < 70.9:
        return "ok"
    if score < 78.4:
        return "critical"
    return "low"


def probe_domain_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def domain_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_pending_tag_policy_preferences_for_preference(
    items: list[PendingTagPolicyPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_domain_preferences_from_preference(items: list[PendingTagPolicyPreference]) -> list[DomainPreference]:
    out: list[DomainPreference] = []
    for item in items:
        derived = new_domain_preference(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_domain_preference(item: DomainPreference) -> str:
    return manual_tag_policy_request_bucket(item.measured_value())
