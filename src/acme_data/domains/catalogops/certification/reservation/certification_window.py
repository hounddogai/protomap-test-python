"""Certification windows: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.override_item.steward_plan import StewardPlan, classify_steward_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CertificationWindowStatus(StrEnum):
    """Where a certification window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CertificationWindow:
    """A certification window as the certification team keeps it."""

    code: str
    title: str
    source: str
    limit: int
    attributes: dict[str, str]
    currency: str
    region: str
    status: CertificationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CertificationWindowStatus) -> bool:
        match self.status:
            case CertificationWindowStatus.PLANNED:
                return next_ == CertificationWindowStatus.SCHEDULED or next_ == CertificationWindowStatus.COMPLETED
            case CertificationWindowStatus.SCHEDULED:
                return next_ == CertificationWindowStatus.IN_PROGRESS or next_ == CertificationWindowStatus.CANCELLED
            case CertificationWindowStatus.IN_PROGRESS:
                return next_ == CertificationWindowStatus.COMPLETED
            case CertificationWindowStatus.COMPLETED:
                return next_ == CertificationWindowStatus.CANCELLED
        return False

    def move_to(self, next_: CertificationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'certification window'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> CertificationWindow:
        return CertificationWindow(
            code=self.code,
            title=self.title,
            source=self.source,
            limit=self.limit,
            attributes=self.attributes,
            currency=self.currency,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_certification_window(code: str, title: str) -> CertificationWindow:
    """Starts a certification window in status planned."""
    return CertificationWindow(
        code=code,
        title=title,
        source="",
        limit=0,
        attributes={},
        currency="",
        region="",
        status=CertificationWindowStatus.PLANNED,
    )


class CertificationWindowRule(Protocol):
    """A rule a certification window must pass. Check returns its problems, or none."""

    def check(self, item: CertificationWindow) -> list[str]: ...


@dataclass
class CertificationWindowRequiredSourceRule:
    message: str

    def check(self, item: CertificationWindow) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationWindowCodePrefixRule:
    prefix: str

    def check(self, item: CertificationWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CertificationWindowRequiredCurrencyRule:
    message: str

    def check(self, item: CertificationWindow) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationWindowRequiredCodeRule:
    message: str

    def check(self, item: CertificationWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationWindowValidator:
    """Runs every rule of a certification window."""

    rules: list[CertificationWindowRule]

    def validate(self, item: CertificationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_window_validator() -> CertificationWindowValidator:
    return CertificationWindowValidator(
        rules=[CertificationWindowRequiredSourceRule(message="certification window needs this field"), CertificationWindowCodePrefixRule(prefix="ACM"), CertificationWindowRequiredCurrencyRule(message="certification window needs an entry"), CertificationWindowRequiredCodeRule(message="certification window needs a value")],
    )


class CertificationWindowStore(Protocol):
    """Keeps certification windows by code."""

    def find(self, code: str) -> CertificationWindow | None: ...

    def save(self, item: CertificationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationWindow]: ...


@dataclass
class MemoryCertificationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationWindow]
    order: list[str]

    def find(self, code: str) -> CertificationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationWindow) -> None:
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

    def list(self) -> list[CertificationWindow]:
        out: list[CertificationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_window_store() -> CertificationWindowStore:
    return MemoryCertificationWindowStore(items={}, order=[])


@dataclass
class CachedCertificationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationWindowStore
    entries: dict[str, CertificationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationWindow]:
        return self.inner.list()


def new_cached_certification_window_store(
    inner: MemoryCertificationWindowStore,
    ttl: int,
    clock: Clock,
) -> CertificationWindowStore:
    return CachedCertificationWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationWindowQuery:
    """Selects certification windows. Empty fields match all."""

    source: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationWindow]) -> list[CertificationWindow]:
        matched: list[CertificationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_windows(
    store: CertificationWindowStore,
    query: CertificationWindowQuery,
) -> list[CertificationWindow]:
    return query.apply(store.list())


@dataclass
class CertificationWindowView:
    """How screens and exports show a certification window."""

    code: str
    title: str
    source_text: str
    limit: str
    currency_text: str
    region_text: str
    status_label: str


def to_certification_window_view(item: CertificationWindow) -> CertificationWindowView:
    return CertificationWindowView(
        code=truncate(item.code, 40),
        title=item.title,
        source_text=item.source,
        limit=str(item.limit),
        currency_text=item.currency,
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_certification_window_views(items: list[CertificationWindow]) -> list[CertificationWindowView]:
    views: list[CertificationWindowView] = []
    for item in items:
        views.append(to_certification_window_view(item))
    return views


def sum_certification_window_view(view: CertificationWindowView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class CertificationWindowReport:
    """Totals of certification windows by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_certification_window_report(
    title: str,
    items: list[CertificationWindow],
    clock: Clock,
) -> CertificationWindowReport:
    groups: dict[str, list[CertificationWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CertificationWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationWindowWorkflow:
    """Moves certification windows through their life cycle and keeps a journal of what it did."""

    store: CertificationWindowStore
    validator: CertificationWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification window {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_certification_window_workflow(store: CertificationWindowStore, clock: Clock) -> CertificationWindowWorkflow:
    return CertificationWindowWorkflow(
        store=store,
        validator=default_certification_window_validator(),
        clock=clock,
        journal=[],
    )


def certification_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_certification_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def certification_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def certification_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88922.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88922.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_steward_plans_for_window(items: list[StewardPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_certification_windows_from_plan(items: list[StewardPlan]) -> list[CertificationWindow]:
    out: list[CertificationWindow] = []
    for item in items:
        derived = new_certification_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_certification_window(item: CertificationWindow) -> str:
    return classify_steward_plan(item.measured_value())
