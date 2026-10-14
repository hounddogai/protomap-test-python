"""Default tag policy baselines: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.summary.capped_certification_summary import (
    classify_capped_certification_summary,
)
from acme_data.domains.catalogops.certification.summary.certification_exception import CertificationException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultTagPolicyBaselineStatus(StrEnum):
    """Where a default tag policy baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultTagPolicyBaseline:
    """A default tag policy baseline as the tag policy team keeps it."""

    code: str
    name: str
    freshness_hours: int
    description: str
    contact_email: str
    created_at: int
    retries: int
    null_ratio: float
    capacity: int
    status: DefaultTagPolicyBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTagPolicyBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultTagPolicyBaselineStatus) -> bool:
        match self.status:
            case DefaultTagPolicyBaselineStatus.CREATED:
                return next_ == DefaultTagPolicyBaselineStatus.VALIDATED or next_ == DefaultTagPolicyBaselineStatus.RETIRED
            case DefaultTagPolicyBaselineStatus.VALIDATED:
                match next_:
                    case DefaultTagPolicyBaselineStatus.RETIRED:
                        return True
                return False
            case DefaultTagPolicyBaselineStatus.PUBLISHED:
                match next_:
                    case DefaultTagPolicyBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultTagPolicyBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default tag policy baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'default tag policy baseline'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.capacity) - float(self.created_at), 2)

    def copy(self) -> DefaultTagPolicyBaseline:
        return DefaultTagPolicyBaseline(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            description=self.description,
            contact_email=self.contact_email,
            created_at=self.created_at,
            retries=self.retries,
            null_ratio=self.null_ratio,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_tag_policy_baseline(code: str, name: str) -> DefaultTagPolicyBaseline:
    """Starts a default tag policy baseline in status created."""
    return DefaultTagPolicyBaseline(
        code=code,
        name=name,
        freshness_hours=0,
        description="",
        contact_email="",
        created_at=0,
        retries=0,
        null_ratio=0.0,
        capacity=0,
        status=DefaultTagPolicyBaselineStatus.CREATED,
    )


class DefaultTagPolicyBaselineRule(Protocol):
    """A rule a default tag policy baseline must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTagPolicyBaseline) -> list[str]: ...


@dataclass
class DefaultTagPolicyBaselineRequiredContactEmailRule:
    message: str

    def check(self, item: DefaultTagPolicyBaseline) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTagPolicyBaselineAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultTagPolicyBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class DefaultTagPolicyBaselineNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultTagPolicyBaseline) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class DefaultTagPolicyBaselineRequiredNameRule:
    message: str

    def check(self, item: DefaultTagPolicyBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTagPolicyBaselineNameLengthRule:
    max_length: int

    def check(self, item: DefaultTagPolicyBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTagPolicyBaselineValidator:
    """Runs every rule of a default tag policy baseline."""

    rules: list[DefaultTagPolicyBaselineRule]

    def validate(self, item: DefaultTagPolicyBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultTagPolicyBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTagPolicyBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_tag_policy_baseline_validator() -> DefaultTagPolicyBaselineValidator:
    return DefaultTagPolicyBaselineValidator(
        rules=[DefaultTagPolicyBaselineRequiredContactEmailRule(message="default tag policy baseline needs this field"), DefaultTagPolicyBaselineAllowedCodeRule(allowed=["scheduled", "legacy"]), DefaultTagPolicyBaselineNullRatioRangeRule(min=9.2, max=1851.8), DefaultTagPolicyBaselineRequiredNameRule(message="default tag policy baseline needs an entry"), DefaultTagPolicyBaselineNameLengthRule(max_length=120)],
    )


class DefaultTagPolicyBaselineStore(Protocol):
    """Keeps default tag policy baselines by code."""

    def find(self, code: str) -> DefaultTagPolicyBaseline | None: ...

    def save(self, item: DefaultTagPolicyBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTagPolicyBaseline]: ...


@dataclass
class MemoryDefaultTagPolicyBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTagPolicyBaseline]
    order: list[str]

    def find(self, code: str) -> DefaultTagPolicyBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTagPolicyBaseline) -> None:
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

    def list(self) -> list[DefaultTagPolicyBaseline]:
        out: list[DefaultTagPolicyBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_tag_policy_baseline_store() -> DefaultTagPolicyBaselineStore:
    return MemoryDefaultTagPolicyBaselineStore(items={}, order=[])


@dataclass
class CachedDefaultTagPolicyBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTagPolicyBaselineStore
    entries: dict[str, DefaultTagPolicyBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTagPolicyBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTagPolicyBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTagPolicyBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTagPolicyBaseline]:
        return self.inner.list()


def new_cached_default_tag_policy_baseline_store(
    inner: MemoryDefaultTagPolicyBaselineStore,
    ttl: int,
    clock: Clock,
) -> DefaultTagPolicyBaselineStore:
    return CachedDefaultTagPolicyBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTagPolicyBaselineQuery:
    """Selects default tag policy baselines. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTagPolicyBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTagPolicyBaseline]) -> list[DefaultTagPolicyBaseline]:
        matched: list[DefaultTagPolicyBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_tag_policy_baselines(
    store: DefaultTagPolicyBaselineStore,
    query: DefaultTagPolicyBaselineQuery,
) -> list[DefaultTagPolicyBaseline]:
    return query.apply(store.list())


@dataclass
class DefaultTagPolicyBaselineView:
    """How screens and exports show a default tag policy baseline."""

    code: str
    name: str
    freshness_hours_text: str
    description_text: str
    contact_email: str
    created_at: str
    retries: str
    null_ratio_text: str
    capacity: str
    status_label: str


def to_default_tag_policy_baseline_view(item: DefaultTagPolicyBaseline) -> DefaultTagPolicyBaselineView:
    return DefaultTagPolicyBaselineView(
        code=item.code,
        name=item.name,
        freshness_hours_text=str(item.freshness_hours),
        description_text=item.description,
        contact_email=item.contact_email,
        created_at=str(item.created_at),
        retries=str(item.retries),
        null_ratio_text=format(item.null_ratio, ".2f"),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_default_tag_policy_baseline_views(
    items: list[DefaultTagPolicyBaseline],
) -> list[DefaultTagPolicyBaselineView]:
    views: list[DefaultTagPolicyBaselineView] = []
    for item in items:
        views.append(to_default_tag_policy_baseline_view(item))
    return views


def sum_default_tag_policy_baseline_view(view: DefaultTagPolicyBaselineView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_created_at = int(view.created_at)
    parsed_retries = int(view.retries)
    return float(parsed_freshness_hours) + float(parsed_created_at) + float(parsed_retries)


@dataclass
class DefaultTagPolicyBaselineReport:
    """Totals of default tag policy baselines by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_default_tag_policy_baseline_report(
    title: str,
    items: list[DefaultTagPolicyBaseline],
    clock: Clock,
) -> DefaultTagPolicyBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultTagPolicyBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultTagPolicyBaselineDesk:
    """Moves default tag policy baselines through their life cycle and keeps a journal of what it did."""

    store: DefaultTagPolicyBaselineStore
    validator: DefaultTagPolicyBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default tag policy baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultTagPolicyBaselineStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default tag policy baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultTagPolicyBaselineStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_tag_policy_baseline_desk(
    store: DefaultTagPolicyBaselineStore,
    clock: Clock,
) -> DefaultTagPolicyBaselineDesk:
    return DefaultTagPolicyBaselineDesk(
        store=store,
        validator=default_default_tag_policy_baseline_validator(),
        clock=clock,
        journal=[],
    )


def default_tag_policy_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def default_tag_policy_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22348.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22348.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_certification_exceptions_for_baseline(items: list[CertificationException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_default_tag_policy_baselines_from_exception(
    items: list[CertificationException],
) -> list[DefaultTagPolicyBaseline]:
    out: list[DefaultTagPolicyBaseline] = []
    for item in items:
        derived = new_default_tag_policy_baseline(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_default_tag_policy_baseline(item: DefaultTagPolicyBaseline) -> str:
    return classify_capped_certification_summary(item.projected_total())
