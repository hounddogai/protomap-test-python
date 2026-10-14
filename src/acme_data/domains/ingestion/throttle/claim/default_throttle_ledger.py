"""Default throttle ledgers: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.ledger.cursor_ledger import CursorLedger, normalize_cursor_ledger_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultThrottleLedgerStatus(StrEnum):
    """Where a default throttle ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultThrottleLedger:
    """One default throttle ledger, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    owner_team: str
    currency: str
    score: float
    status: DefaultThrottleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultThrottleLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultThrottleLedgerStatus) -> bool:
        match self.status:
            case DefaultThrottleLedgerStatus.OPEN:
                return next_ == DefaultThrottleLedgerStatus.IN_REVIEW or next_ == DefaultThrottleLedgerStatus.REOPENED
            case DefaultThrottleLedgerStatus.IN_REVIEW:
                return next_ == DefaultThrottleLedgerStatus.REOPENED
            case DefaultThrottleLedgerStatus.RESOLVED:
                match next_:
                    case DefaultThrottleLedgerStatus.REOPENED | DefaultThrottleLedgerStatus.ARCHIVED:
                        return True
                return False
            case DefaultThrottleLedgerStatus.REOPENED:
                return next_ == DefaultThrottleLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultThrottleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default throttle ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default throttle ledger'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> DefaultThrottleLedger:
        return DefaultThrottleLedger(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            owner_team=self.owner_team,
            currency=self.currency,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_throttle_ledger(code: str, title: str) -> DefaultThrottleLedger:
    """Starts a default throttle ledger in status open."""
    return DefaultThrottleLedger(
        code=code,
        title=title,
        job_id="",
        owner_team="",
        currency="",
        score=0.0,
        status=DefaultThrottleLedgerStatus.OPEN,
    )


class DefaultThrottleLedgerRule(Protocol):
    """A rule a default throttle ledger must pass. Check returns its problems, or none."""

    def check(self, item: DefaultThrottleLedger) -> list[str]: ...


@dataclass
class DefaultThrottleLedgerRequiredJobIdRule:
    message: str

    def check(self, item: DefaultThrottleLedger) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultThrottleLedgerRequiredOwnerTeamRule:
    message: str

    def check(self, item: DefaultThrottleLedger) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultThrottleLedgerCodeLengthRule:
    max_length: int

    def check(self, item: DefaultThrottleLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultThrottleLedgerValidator:
    """Runs every rule of a default throttle ledger."""

    rules: list[DefaultThrottleLedgerRule]

    def validate(self, item: DefaultThrottleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultThrottleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultThrottleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_throttle_ledger_validator() -> DefaultThrottleLedgerValidator:
    return DefaultThrottleLedgerValidator(
        rules=[DefaultThrottleLedgerRequiredJobIdRule(message="default throttle ledger needs this field"), DefaultThrottleLedgerRequiredOwnerTeamRule(message="default throttle ledger needs a value"), DefaultThrottleLedgerCodeLengthRule(max_length=255)],
    )


class DefaultThrottleLedgerStore(Protocol):
    """Keeps default throttle ledgers by code."""

    def find(self, code: str) -> DefaultThrottleLedger | None: ...

    def save(self, item: DefaultThrottleLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultThrottleLedger]: ...


@dataclass
class MemoryDefaultThrottleLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultThrottleLedger]
    order: list[str]

    def find(self, code: str) -> DefaultThrottleLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultThrottleLedger) -> None:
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

    def list(self) -> list[DefaultThrottleLedger]:
        out: list[DefaultThrottleLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_throttle_ledger_store() -> DefaultThrottleLedgerStore:
    return MemoryDefaultThrottleLedgerStore(items={}, order=[])


@dataclass
class CachedDefaultThrottleLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultThrottleLedgerStore
    entries: dict[str, DefaultThrottleLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultThrottleLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultThrottleLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultThrottleLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultThrottleLedger]:
        return self.inner.list()


def new_cached_default_throttle_ledger_store(
    inner: MemoryDefaultThrottleLedgerStore,
    ttl: int,
    clock: Clock,
) -> DefaultThrottleLedgerStore:
    return CachedDefaultThrottleLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultThrottleLedgerQuery:
    """Selects default throttle ledgers. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultThrottleLedger) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultThrottleLedger]) -> list[DefaultThrottleLedger]:
        matched: list[DefaultThrottleLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_throttle_ledgers(
    store: DefaultThrottleLedgerStore,
    query: DefaultThrottleLedgerQuery,
) -> list[DefaultThrottleLedger]:
    return query.apply(store.list())


class DefaultThrottleLedgerFactor(Protocol):
    """One step of the default throttle ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultThrottleLedger, value: float) -> float: ...


@dataclass
class PercentDefaultThrottleLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultThrottleLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultThrottleLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultThrottleLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultThrottleLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultThrottleLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultThrottleLedgerEngine:
    """Runs the default throttle ledger steps in order and keeps a trace of each."""

    steps: list[DefaultThrottleLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultThrottleLedger) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DefaultThrottleLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_throttle_ledger_engine() -> DefaultThrottleLedgerEngine:
    return DefaultThrottleLedgerEngine(
        steps=[PercentDefaultThrottleLedgerAdjuster(percent=10.8), RoundingDefaultThrottleLedgerAdjuster(step=1.0), MinimumDefaultThrottleLedgerAdjuster(minimum=24.8)],
        trace=[],
        floor=0.5,
        ceiling=25051.1,
    )


@dataclass
class DefaultThrottleLedgerView:
    """How screens and exports show a default throttle ledger."""

    code_text: str
    title: str
    job_id: str
    owner_team_text: str
    currency: str
    score_text: str
    status_label: str


def to_default_throttle_ledger_view(item: DefaultThrottleLedger) -> DefaultThrottleLedgerView:
    return DefaultThrottleLedgerView(
        code_text=item.code,
        title=item.title,
        job_id=item.job_id,
        owner_team_text=item.owner_team,
        currency=item.currency,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_throttle_ledger_views(items: list[DefaultThrottleLedger]) -> list[DefaultThrottleLedgerView]:
    views: list[DefaultThrottleLedgerView] = []
    for item in items:
        views.append(to_default_throttle_ledger_view(item))
    return views


def sum_default_throttle_ledger_view(view: DefaultThrottleLedgerView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class DefaultThrottleLedgerReport:
    """Totals of default throttle ledgers by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_default_throttle_ledger_report(
    title: str,
    items: list[DefaultThrottleLedger],
    clock: Clock,
) -> DefaultThrottleLedgerReport:
    groups: dict[str, list[DefaultThrottleLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultThrottleLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultThrottleLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_default_throttle_ledger(score: float) -> str:
    """Names the band a default throttle ledger score falls in."""
    if score < 19.4:
        return "high"
    if score < 65.4:
        return "watch"
    return "medium"


def default_throttle_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_default_throttle_ledger_code(code: str) -> str:
    """Puts a default throttle ledger code in its canonical DTL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DTL-"):
        return clean
    return f"DTL-{clean.replace(' ', '-')}"


def default_throttle_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cursor_ledgers_for_ledger(items: list[CursorLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_default_throttle_ledgers_from_ledger(items: list[CursorLedger]) -> list[DefaultThrottleLedger]:
    out: list[DefaultThrottleLedger] = []
    for item in items:
        derived = new_default_throttle_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_default_throttle_ledger(item: DefaultThrottleLedger) -> str:
    return normalize_cursor_ledger_code(item.code)
