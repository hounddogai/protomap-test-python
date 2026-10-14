"""Manual glossary term baselines: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualGlossaryTermBaselineStatus(StrEnum):
    """Where a manual glossary term baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualGlossaryTermBaseline:
    """A manual glossary term baseline. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    job_id: str
    budget: float
    reviewer: str
    batch_size: int
    attempts: int
    approved: bool
    owner_team: str
    status: ManualGlossaryTermBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualGlossaryTermBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualGlossaryTermBaselineStatus) -> bool:
        match self.status:
            case ManualGlossaryTermBaselineStatus.NEW:
                match next_:
                    case ManualGlossaryTermBaselineStatus.QUEUED | ManualGlossaryTermBaselineStatus.RUNNING:
                        return True
                return False
            case ManualGlossaryTermBaselineStatus.QUEUED:
                return next_ == ManualGlossaryTermBaselineStatus.RUNNING or next_ == ManualGlossaryTermBaselineStatus.FAILED
            case ManualGlossaryTermBaselineStatus.RUNNING:
                match next_:
                    case ManualGlossaryTermBaselineStatus.DONE | ManualGlossaryTermBaselineStatus.FAILED:
                        return True
                return False
            case ManualGlossaryTermBaselineStatus.DONE:
                match next_:
                    case ManualGlossaryTermBaselineStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualGlossaryTermBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual glossary term baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.attempts) - float(self.batch_size), 2)

    def copy(self) -> ManualGlossaryTermBaseline:
        return ManualGlossaryTermBaseline(
            code=self.code,
            name=self.name,
            archived=self.archived,
            job_id=self.job_id,
            budget=self.budget,
            reviewer=self.reviewer,
            batch_size=self.batch_size,
            attempts=self.attempts,
            approved=self.approved,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_glossary_term_baseline(code: str, name: str) -> ManualGlossaryTermBaseline:
    """Starts a manual glossary term baseline in status new."""
    return ManualGlossaryTermBaseline(
        code=code,
        name=name,
        archived=False,
        job_id="",
        budget=0.0,
        reviewer="",
        batch_size=0,
        attempts=0,
        approved=False,
        owner_team="",
        status=ManualGlossaryTermBaselineStatus.NEW,
    )


class ManualGlossaryTermBaselineRule(Protocol):
    """A rule a manual glossary term baseline must pass. Check returns its problems, or none."""

    def check(self, item: ManualGlossaryTermBaseline) -> list[str]: ...


@dataclass
class ManualGlossaryTermBaselineRequiredJobIdRule:
    message: str

    def check(self, item: ManualGlossaryTermBaseline) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualGlossaryTermBaselineBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ManualGlossaryTermBaseline) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ManualGlossaryTermBaselineRequiredNameRule:
    message: str

    def check(self, item: ManualGlossaryTermBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualGlossaryTermBaselineJobIdLengthRule:
    max_length: int

    def check(self, item: ManualGlossaryTermBaseline) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualGlossaryTermBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ManualGlossaryTermBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualGlossaryTermBaselineArchivedGuardRule:
    limit: float

    def check(self, item: ManualGlossaryTermBaseline) -> list[str]:
        if item.archived and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while archived"]
        return []


@dataclass
class ManualGlossaryTermBaselineValidator:
    """Runs every rule of a manual glossary term baseline."""

    rules: list[ManualGlossaryTermBaselineRule]

    def validate(self, item: ManualGlossaryTermBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualGlossaryTermBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualGlossaryTermBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_glossary_term_baseline_validator() -> ManualGlossaryTermBaselineValidator:
    return ManualGlossaryTermBaselineValidator(
        rules=[ManualGlossaryTermBaselineRequiredJobIdRule(message="manual glossary term baseline needs a value"), ManualGlossaryTermBaselineBudgetRangeRule(min=7.2, max=3974.4), ManualGlossaryTermBaselineRequiredNameRule(message="manual glossary term baseline needs a value"), ManualGlossaryTermBaselineJobIdLengthRule(max_length=120), ManualGlossaryTermBaselineCodePrefixRule(prefix="Q"), ManualGlossaryTermBaselineArchivedGuardRule(limit=10.0)],
    )


class ManualGlossaryTermBaselineStore(Protocol):
    """Keeps manual glossary term baselines by code."""

    def find(self, code: str) -> ManualGlossaryTermBaseline | None: ...

    def save(self, item: ManualGlossaryTermBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualGlossaryTermBaseline]: ...


@dataclass
class MemoryManualGlossaryTermBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualGlossaryTermBaseline]
    order: list[str]

    def find(self, code: str) -> ManualGlossaryTermBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualGlossaryTermBaseline) -> None:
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

    def list(self) -> list[ManualGlossaryTermBaseline]:
        out: list[ManualGlossaryTermBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_glossary_term_baseline_store() -> ManualGlossaryTermBaselineStore:
    return MemoryManualGlossaryTermBaselineStore(items={}, order=[])


@dataclass
class CachedManualGlossaryTermBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualGlossaryTermBaselineStore
    entries: dict[str, ManualGlossaryTermBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualGlossaryTermBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualGlossaryTermBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualGlossaryTermBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualGlossaryTermBaseline]:
        return self.inner.list()


def new_cached_manual_glossary_term_baseline_store(
    inner: MemoryManualGlossaryTermBaselineStore,
    ttl: int,
    clock: Clock,
) -> ManualGlossaryTermBaselineStore:
    return CachedManualGlossaryTermBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualGlossaryTermBaselineQuery:
    """Selects manual glossary term baselines. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualGlossaryTermBaseline) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualGlossaryTermBaseline]) -> list[ManualGlossaryTermBaseline]:
        matched: list[ManualGlossaryTermBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_glossary_term_baselines(
    store: ManualGlossaryTermBaselineStore,
    query: ManualGlossaryTermBaselineQuery,
) -> list[ManualGlossaryTermBaseline]:
    return query.apply(store.list())


class ManualGlossaryTermBaselineAdjuster(Protocol):
    """One step of the manual glossary term baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualGlossaryTermBaseline, value: float) -> float: ...


@dataclass
class MinimumManualGlossaryTermBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualGlossaryTermBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamManualGlossaryTermBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ManualGlossaryTermBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualGlossaryTermBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualGlossaryTermBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualGlossaryTermBaselineBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ManualGlossaryTermBaseline, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class ManualGlossaryTermBaselineEngine:
    """Runs the manual glossary term baseline steps in order and keeps a trace of each."""

    steps: list[ManualGlossaryTermBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualGlossaryTermBaseline) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualGlossaryTermBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_glossary_term_baseline_engine(flags: Registry) -> ManualGlossaryTermBaselineEngine:
    return ManualGlossaryTermBaselineEngine(
        steps=[MinimumManualGlossaryTermBaselineAdjuster(minimum=19.0), OwnerTeamManualGlossaryTermBaselineAdjuster(factors={"north": 0.99}), FlaggedManualGlossaryTermBaselineAdjuster(flags=flags, flag="manual-glossary-term-baseline-default", percent=-5.9), ManualGlossaryTermBaselineBudgetOffsetAdjuster(weight=0.94)],
        trace=[],
        floor=2.0,
        ceiling=42405.9,
    )


@dataclass
class ManualGlossaryTermBaselineView:
    """How screens and exports show a manual glossary term baseline."""

    code: str
    name: str
    archived_text: str
    job_id: str
    budget: str
    reviewer: str
    batch_size_text: str
    attempts_text: str
    approved_text: str
    owner_team_text: str
    status_label: str


def to_manual_glossary_term_baseline_view(item: ManualGlossaryTermBaseline) -> ManualGlossaryTermBaselineView:
    return ManualGlossaryTermBaselineView(
        code=item.code,
        name=truncate(item.name, 120),
        archived_text=f"{item.archived}",
        job_id=item.job_id,
        budget=format(item.budget, ".2f"),
        reviewer=item.reviewer,
        batch_size_text=str(item.batch_size),
        attempts_text=str(item.attempts),
        approved_text=f"{item.approved}",
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_manual_glossary_term_baseline_views(
    items: list[ManualGlossaryTermBaseline],
) -> list[ManualGlossaryTermBaselineView]:
    views: list[ManualGlossaryTermBaselineView] = []
    for item in items:
        views.append(to_manual_glossary_term_baseline_view(item))
    return views


def sum_manual_glossary_term_baseline_view(view: ManualGlossaryTermBaselineView) -> float:
    parsed_budget = float(view.budget)
    parsed_batch_size = int(view.batch_size_text)
    parsed_attempts = int(view.attempts_text)
    return parsed_budget + float(parsed_batch_size) + float(parsed_attempts)


@dataclass
class ManualGlossaryTermBaselineReport:
    """Totals of manual glossary term baselines by owner team."""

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


def build_manual_glossary_term_baseline_report(
    title: str,
    items: list[ManualGlossaryTermBaseline],
    clock: Clock,
) -> ManualGlossaryTermBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualGlossaryTermBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualGlossaryTermBaselineService:
    """Moves manual glossary term baselines through their life cycle and keeps a journal of what it did."""

    store: ManualGlossaryTermBaselineStore
    validator: ManualGlossaryTermBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ManualGlossaryTermBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual glossary term baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualGlossaryTermBaselineStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual glossary term baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualGlossaryTermBaselineStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual glossary term baseline {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_manual_glossary_term_baseline_service(
    store: ManualGlossaryTermBaselineStore,
    clock: Clock,
    flags: Registry,
) -> ManualGlossaryTermBaselineService:
    return ManualGlossaryTermBaselineService(
        store=store,
        validator=default_manual_glossary_term_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_glossary_term_baseline_engine(flags),
    )


def probe_manual_glossary_term_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-glossary-term-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_manual_glossary_term_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_glossary_term_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_manual_glossary_term_baseline(score: float) -> str:
    """Names the band a manual glossary term baseline score falls in."""
    if score < 37.9:
        return "high"
    if score < 84.3:
        return "critical"
    return "elevated"
