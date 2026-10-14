"""View agreements: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.request.query_plan_request import classify_query_plan_request
from acme_data.domains.semantic.query_plan.request.regional_query_plan_batch import RegionalQueryPlanBatch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewAgreementStatus(StrEnum):
    """Where a view agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ViewAgreement:
    """One view agreement, with what the planners need to act on it."""

    code: str
    title: str
    region: str
    currency: str
    attempts: int
    status: ViewAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ViewAgreementStatus) -> bool:
        match self.status:
            case ViewAgreementStatus.CREATED:
                return next_ == ViewAgreementStatus.VALIDATED or next_ == ViewAgreementStatus.RETIRED
            case ViewAgreementStatus.VALIDATED:
                return next_ == ViewAgreementStatus.PUBLISHED or next_ == ViewAgreementStatus.RETIRED
            case ViewAgreementStatus.PUBLISHED:
                match next_:
                    case ViewAgreementStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> ViewAgreement:
        return ViewAgreement(
            code=self.code,
            title=self.title,
            region=self.region,
            currency=self.currency,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_view_agreement(code: str, title: str) -> ViewAgreement:
    """Starts a view agreement in status created."""
    return ViewAgreement(
        code=code,
        title=title,
        region="",
        currency="",
        attempts=0,
        status=ViewAgreementStatus.CREATED,
    )


class ViewAgreementRule(Protocol):
    """A rule a view agreement must pass. Check returns its problems, or none."""

    def check(self, item: ViewAgreement) -> list[str]: ...


@dataclass
class ViewAgreementRequiredRegionRule:
    message: str

    def check(self, item: ViewAgreement) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewAgreementCurrencyLengthRule:
    max_length: int

    def check(self, item: ViewAgreement) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewAgreementRequiredCodeRule:
    message: str

    def check(self, item: ViewAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewAgreementValidator:
    """Runs every rule of a view agreement."""

    rules: list[ViewAgreementRule]

    def validate(self, item: ViewAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_agreement_validator() -> ViewAgreementValidator:
    return ViewAgreementValidator(
        rules=[ViewAgreementRequiredRegionRule(message="view agreement needs an entry"), ViewAgreementCurrencyLengthRule(max_length=32), ViewAgreementRequiredCodeRule(message="view agreement needs an entry")],
    )


class ViewAgreementStore(Protocol):
    """Keeps view agreements by code."""

    def find(self, code: str) -> ViewAgreement | None: ...

    def save(self, item: ViewAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewAgreement]: ...


@dataclass
class MemoryViewAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewAgreement]
    order: list[str]

    def find(self, code: str) -> ViewAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewAgreement) -> None:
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

    def list(self) -> list[ViewAgreement]:
        out: list[ViewAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_agreement_store() -> ViewAgreementStore:
    return MemoryViewAgreementStore(items={}, order=[])


@dataclass
class CachedViewAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewAgreementStore
    entries: dict[str, ViewAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewAgreement]:
        return self.inner.list()


def new_cached_view_agreement_store(inner: MemoryViewAgreementStore, ttl: int, clock: Clock) -> ViewAgreementStore:
    return CachedViewAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewAgreementQuery:
    """Selects view agreements. Empty fields match all."""

    region: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewAgreement) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewAgreement]) -> list[ViewAgreement]:
        matched: list[ViewAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_agreements(store: ViewAgreementStore, query: ViewAgreementQuery) -> list[ViewAgreement]:
    return query.apply(store.list())


@dataclass
class ViewAgreementView:
    """How screens and exports show a view agreement."""

    code_text: str
    title: str
    region_text: str
    currency: str
    attempts_text: str
    status_label: str


def to_view_agreement_view(item: ViewAgreement) -> ViewAgreementView:
    return ViewAgreementView(
        code_text=item.code,
        title=item.title,
        region_text=item.region,
        currency=item.currency,
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_view_agreement_views(items: list[ViewAgreement]) -> list[ViewAgreementView]:
    views: list[ViewAgreementView] = []
    for item in items:
        views.append(to_view_agreement_view(item))
    return views


def sum_view_agreement_view(view: ViewAgreementView) -> float:
    parsed_attempts = int(view.attempts_text)
    return float(parsed_attempts)


@dataclass
class ViewAgreementReport:
    """Totals of view agreements by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_view_agreement_report(title: str, items: list[ViewAgreement], clock: Clock) -> ViewAgreementReport:
    groups: dict[str, list[ViewAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ViewAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewAgreementManager:
    """Moves view agreements through their life cycle and keeps a journal of what it did."""

    store: ViewAgreementStore
    validator: ViewAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewAgreementStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewAgreementStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_view_agreement_manager(store: ViewAgreementStore, clock: Clock) -> ViewAgreementManager:
    return ViewAgreementManager(store=store, validator=default_view_agreement_validator(), clock=clock, journal=[])


def view_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_view_agreement(score: float) -> str:
    """Names the band a view agreement score falls in."""
    if score < 36.1:
        return "high"
    if score < 38.9:
        return "minimal"
    if score < 69.1:
        return "elevated"
    if score < 75.6:
        return "ok"
    return "critical"


def summarize_regional_query_plan_batches_for_agreement(items: list[RegionalQueryPlanBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_view_agreements_from_batch(items: list[RegionalQueryPlanBatch]) -> list[ViewAgreement]:
    out: list[ViewAgreement] = []
    for item in items:
        derived = new_view_agreement(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_view_agreement(item: ViewAgreement) -> str:
    return classify_query_plan_request(item.measured_value())
