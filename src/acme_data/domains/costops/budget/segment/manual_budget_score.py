"""Manual budget scores: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualBudgetScoreStatus(StrEnum):
    """Where a manual budget score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualBudgetScore:
    """A manual budget score. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    currency: str
    external_ref: str
    summary: str
    phone: str
    watermark: int
    status: ManualBudgetScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBudgetScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualBudgetScoreStatus) -> bool:
        match self.status:
            case ManualBudgetScoreStatus.OPEN:
                match next_:
                    case ManualBudgetScoreStatus.RESOLVED:
                        return True
                return False
            case ManualBudgetScoreStatus.IN_REVIEW:
                return next_ == ManualBudgetScoreStatus.REOPENED
            case ManualBudgetScoreStatus.RESOLVED:
                return next_ == ManualBudgetScoreStatus.REOPENED or next_ == ManualBudgetScoreStatus.ARCHIVED
            case ManualBudgetScoreStatus.REOPENED:
                match next_:
                    case ManualBudgetScoreStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualBudgetScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual budget score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> ManualBudgetScore:
        return ManualBudgetScore(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            currency=self.currency,
            external_ref=self.external_ref,
            summary=self.summary,
            phone=self.phone,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_budget_score(code: str, title: str) -> ManualBudgetScore:
    """Starts a manual budget score in status open."""
    return ManualBudgetScore(
        code=code,
        title=title,
        owner_id="",
        currency="",
        external_ref="",
        summary="",
        phone="",
        watermark=0,
        status=ManualBudgetScoreStatus.OPEN,
    )


class ManualBudgetScoreRule(Protocol):
    """A rule a manual budget score must pass. Check returns its problems, or none."""

    def check(self, item: ManualBudgetScore) -> list[str]: ...


@dataclass
class ManualBudgetScoreCodeLengthRule:
    max_length: int

    def check(self, item: ManualBudgetScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualBudgetScoreOwnerIdLengthRule:
    max_length: int

    def check(self, item: ManualBudgetScore) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualBudgetScoreRequiredOwnerIdRule:
    message: str

    def check(self, item: ManualBudgetScore) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBudgetScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualBudgetScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ManualBudgetScoreValidator:
    """Runs every rule of a manual budget score."""

    rules: list[ManualBudgetScoreRule]

    def validate(self, item: ManualBudgetScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualBudgetScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBudgetScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_budget_score_validator() -> ManualBudgetScoreValidator:
    return ManualBudgetScoreValidator(
        rules=[ManualBudgetScoreCodeLengthRule(max_length=120), ManualBudgetScoreOwnerIdLengthRule(max_length=120), ManualBudgetScoreRequiredOwnerIdRule(message="manual budget score needs a value"), ManualBudgetScoreAllowedCodeRule(allowed=["batched"])],
    )


class ManualBudgetScoreStore(Protocol):
    """Keeps manual budget scores by code."""

    def find(self, code: str) -> ManualBudgetScore | None: ...

    def save(self, item: ManualBudgetScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBudgetScore]: ...


@dataclass
class MemoryManualBudgetScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBudgetScore]
    order: list[str]

    def find(self, code: str) -> ManualBudgetScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBudgetScore) -> None:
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

    def list(self) -> list[ManualBudgetScore]:
        out: list[ManualBudgetScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_budget_score_store() -> ManualBudgetScoreStore:
    return MemoryManualBudgetScoreStore(items={}, order=[])


@dataclass
class CachedManualBudgetScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBudgetScoreStore
    entries: dict[str, ManualBudgetScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBudgetScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBudgetScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBudgetScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBudgetScore]:
        return self.inner.list()


def new_cached_manual_budget_score_store(
    inner: MemoryManualBudgetScoreStore,
    ttl: int,
    clock: Clock,
) -> ManualBudgetScoreStore:
    return CachedManualBudgetScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualBudgetScoreQuery:
    """Selects manual budget scores. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBudgetScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBudgetScore]) -> list[ManualBudgetScore]:
        matched: list[ManualBudgetScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_budget_scores(
    store: ManualBudgetScoreStore,
    query: ManualBudgetScoreQuery,
) -> list[ManualBudgetScore]:
    return query.apply(store.list())


@dataclass
class ManualBudgetScoreView:
    """How screens and exports show a manual budget score."""

    code_text: str
    title: str
    owner_id: str
    currency_text: str
    external_ref_text: str
    summary_text: str
    phone_text: str
    watermark: str
    status_label: str


def to_manual_budget_score_view(item: ManualBudgetScore) -> ManualBudgetScoreView:
    return ManualBudgetScoreView(
        code_text=item.code,
        title=item.title,
        owner_id=item.owner_id,
        currency_text=item.currency,
        external_ref_text=item.external_ref,
        summary_text=item.summary,
        phone_text=truncate(item.phone, 120),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_manual_budget_score_views(items: list[ManualBudgetScore]) -> list[ManualBudgetScoreView]:
    views: list[ManualBudgetScoreView] = []
    for item in items:
        views.append(to_manual_budget_score_view(item))
    return views


def sum_manual_budget_score_view(view: ManualBudgetScoreView) -> float:
    parsed_watermark = int(view.watermark)
    return float(parsed_watermark)


@dataclass
class ManualBudgetScoreReport:
    """Totals of manual budget scores by title."""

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


def build_manual_budget_score_report(
    title: str,
    items: list[ManualBudgetScore],
    clock: Clock,
) -> ManualBudgetScoreReport:
    groups: dict[str, list[ManualBudgetScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualBudgetScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualBudgetScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualBudgetScoreManager:
    """Moves manual budget scores through their life cycle and keeps a journal of what it did."""

    store: ManualBudgetScoreStore
    validator: ManualBudgetScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual budget score {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualBudgetScoreStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual budget score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualBudgetScoreStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_manual_budget_score_manager(store: ManualBudgetScoreStore, clock: Clock) -> ManualBudgetScoreManager:
    return ManualBudgetScoreManager(
        store=store,
        validator=default_manual_budget_score_validator(),
        clock=clock,
        journal=[],
    )


def manual_budget_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_manual_budget_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-budget-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
