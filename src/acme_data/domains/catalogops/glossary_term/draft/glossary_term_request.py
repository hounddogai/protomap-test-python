"""Glossary term requests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermRequestStatus(StrEnum):
    """Where a glossary term request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlossaryTermRequest:
    """One glossary term request, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    attributes: dict[str, str]
    grace_days: int
    summary: str
    score: float
    status: GlossaryTermRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermRequestStatus) -> bool:
        match self.status:
            case GlossaryTermRequestStatus.IDLE:
                return next_ == GlossaryTermRequestStatus.DRAINING
            case GlossaryTermRequestStatus.WARMING:
                return next_ == GlossaryTermRequestStatus.STOPPED
            case GlossaryTermRequestStatus.READY:
                match next_:
                    case GlossaryTermRequestStatus.STOPPED:
                        return True
                return False
            case GlossaryTermRequestStatus.DRAINING:
                return next_ == GlossaryTermRequestStatus.STOPPED
        return False

    def move_to(self, next_: GlossaryTermRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.grace_days) * self.score, 2)

    def copy(self) -> GlossaryTermRequest:
        return GlossaryTermRequest(
            code=self.code,
            name=self.name,
            description=self.description,
            attributes=self.attributes,
            grace_days=self.grace_days,
            summary=self.summary,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_request(code: str, name: str) -> GlossaryTermRequest:
    """Starts a glossary term request in status idle."""
    return GlossaryTermRequest(
        code=code,
        name=name,
        description="",
        attributes={},
        grace_days=0,
        summary="",
        score=0.0,
        status=GlossaryTermRequestStatus.IDLE,
    )


class GlossaryTermRequestRule(Protocol):
    """A rule a glossary term request must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermRequest) -> list[str]: ...


@dataclass
class GlossaryTermRequestRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermRequestCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermRequestNameLengthRule:
    max_length: int

    def check(self, item: GlossaryTermRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermRequestDescriptionLengthRule:
    max_length: int

    def check(self, item: GlossaryTermRequest) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermRequestAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: GlossaryTermRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is not allowed"]
        return []


@dataclass
class GlossaryTermRequestValidator:
    """Runs every rule of a glossary term request."""

    rules: list[GlossaryTermRequestRule]

    def validate(self, item: GlossaryTermRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_request_validator() -> GlossaryTermRequestValidator:
    return GlossaryTermRequestValidator(
        rules=[GlossaryTermRequestRequiredCodeRule(message="glossary term request needs a value"), GlossaryTermRequestCodePrefixRule(prefix="X"), GlossaryTermRequestNameLengthRule(max_length=120), GlossaryTermRequestDescriptionLengthRule(max_length=16), GlossaryTermRequestAllowedDescriptionRule(allowed=[])],
    )


class GlossaryTermRequestStore(Protocol):
    """Keeps glossary term requests by code."""

    def find(self, code: str) -> GlossaryTermRequest | None: ...

    def save(self, item: GlossaryTermRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermRequest]: ...


@dataclass
class MemoryGlossaryTermRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermRequest]
    order: list[str]

    def find(self, code: str) -> GlossaryTermRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermRequest) -> None:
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

    def list(self) -> list[GlossaryTermRequest]:
        out: list[GlossaryTermRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_request_store() -> GlossaryTermRequestStore:
    return MemoryGlossaryTermRequestStore(items={}, order=[])


@dataclass
class CachedGlossaryTermRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermRequestStore
    entries: dict[str, GlossaryTermRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermRequest]:
        return self.inner.list()


def new_cached_glossary_term_request_store(
    inner: MemoryGlossaryTermRequestStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermRequestStore:
    return CachedGlossaryTermRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermRequestQuery:
    """Selects glossary term requests. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermRequest]) -> list[GlossaryTermRequest]:
        matched: list[GlossaryTermRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_requests(
    store: GlossaryTermRequestStore,
    query: GlossaryTermRequestQuery,
) -> list[GlossaryTermRequest]:
    return query.apply(store.list())


class GlossaryTermRequestModifier(Protocol):
    """One step of the glossary term request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermRequest, value: float) -> float: ...


@dataclass
class PercentGlossaryTermRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlossaryTermRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlossaryTermRequestScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: GlossaryTermRequest, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class NameGlossaryTermRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlossaryTermRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapGlossaryTermRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlossaryTermRequestEngine:
    """Runs the glossary term request steps in order and keeps a trace of each."""

    steps: list[GlossaryTermRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlossaryTermRequest) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[GlossaryTermRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_glossary_term_request_engine() -> GlossaryTermRequestEngine:
    return GlossaryTermRequestEngine(
        steps=[PercentGlossaryTermRequestAdjuster(percent=5.6), RoundingGlossaryTermRequestAdjuster(step=5.0), GlossaryTermRequestScoreOffsetAdjuster(weight=1.67), NameGlossaryTermRequestAdjuster(factors={"north": 1.32, "online": 0.77}), CapGlossaryTermRequestAdjuster(cap=40514.0)],
        trace=[],
        floor=3.6,
        ceiling=89006.7,
    )


@dataclass
class GlossaryTermRequestView:
    """How screens and exports show a glossary term request."""

    code_text: str
    name_text: str
    description: str
    grace_days: str
    summary: str
    score: str
    status_label: str


def to_glossary_term_request_view(item: GlossaryTermRequest) -> GlossaryTermRequestView:
    return GlossaryTermRequestView(
        code_text=item.code,
        name_text=item.name,
        description=item.description,
        grace_days=str(item.grace_days),
        summary=item.summary,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_request_views(items: list[GlossaryTermRequest]) -> list[GlossaryTermRequestView]:
    views: list[GlossaryTermRequestView] = []
    for item in items:
        views.append(to_glossary_term_request_view(item))
    return views


def sum_glossary_term_request_view(view: GlossaryTermRequestView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_score = float(view.score)
    return float(parsed_grace_days) + parsed_score


@dataclass
class GlossaryTermRequestReport:
    """Totals of glossary term requests by name."""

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


def build_glossary_term_request_report(
    title: str,
    items: list[GlossaryTermRequest],
    clock: Clock,
) -> GlossaryTermRequestReport:
    groups: dict[str, list[GlossaryTermRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return GlossaryTermRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermRequestWorkflow:
    """Moves glossary term requests through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermRequestStore
    validator: GlossaryTermRequestValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term request {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term request {code} not found")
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


def new_glossary_term_request_workflow(
    store: GlossaryTermRequestStore,
    clock: Clock,
) -> GlossaryTermRequestWorkflow:
    return GlossaryTermRequestWorkflow(
        store=store,
        validator=default_glossary_term_request_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_request_engine(),
    )


def probe_glossary_term_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
