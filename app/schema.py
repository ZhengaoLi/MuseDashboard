"""Validation models for the Muse update protocol."""
import re
from datetime import date, datetime, time
from typing import Annotated, Literal, Optional, Union
from zoneinfo import ZoneInfo
import os

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

LOCAL = ZoneInfo(os.environ.get("TZ") or "UTC")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def check_dt(s: str) -> str:
    try:
        if _DATE_RE.match(s):
            date.fromisoformat(s)
        else:
            datetime.fromisoformat(s)
    except ValueError:
        raise ValueError("expected ISO 8601 date (YYYY-MM-DD) or datetime (YYYY-MM-DDTHH:MM[:SS][+TZ])")
    return s


def to_ts(s, end_of_day=False):
    if not s:
        return None
    if _DATE_RE.match(s):
        dt = datetime.combine(date.fromisoformat(s), time(23, 59, 59) if end_of_day else time(0, 0), tzinfo=LOCAL)
    else:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=LOCAL)
    return dt.timestamp()


def check_plan_date(s: str) -> str:
    if not _DATE_RE.match(s):
        raise ValueError("planned_for must be a local calendar date YYYY-MM-DD")
    try:
        date.fromisoformat(s)
    except ValueError:
        raise ValueError("planned_for is not a real date")
    return s


Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Dt = Annotated[str, AfterValidator(check_dt)]
PlanDate = Annotated[str, AfterValidator(check_plan_date)]

Basis = Literal["observed", "planned", "recommended", "unknown"]
AREAS = [("research", "Research"), ("course", "Courses"), ("career", "Career"), ("admin", "Admin"),
         ("purchase", "Purchases"), ("logistics", "Logistics"), ("health", "Health"), ("life", "Life"), ("system", "System")]
Area = Literal["research", "course", "career", "admin", "purchase", "logistics", "health", "life", "system"]
TEMPLATES = Literal["generic", "paper", "review", "course", "application", "purchase", "order", "cycle", "log", "admin", "event"]
Priority = Literal["p0", "p1", "p2", "p3", "unknown"]


class Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Focus(Base):
    title: Title
    reason: Optional[Text] = None
    project: Optional[Id] = None
    task: Optional[Id] = None
    priority: Optional[Priority] = None
    deadline: Optional[Dt] = None
    basis: Optional[Basis] = None


class Item(Base):
    id: Id
    delete: bool = False


class Linked(Item):
    """Optional links shared by every record: stable area enum, stable thread id, soft-merge pointer."""
    area: Optional[Area] = None
    thread: Optional[Id] = None
    merged_into: Optional[Id] = None


_SID = r"^[a-z][a-z0-9_]{1,40}$"
_FORBIDDEN_INTENT = ("pay", "purchase", "buy", "transfer", "send", "email", "mail", "delete", "wire", "withdraw", "checkout", "order", "submit_payment", "post", "publish", "sign")


class UiChoice(Base):
    value: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,30}$")]
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class UiStep(Base):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,20}$")]
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    choices: Annotated[list[UiChoice], Field(min_length=2, max_length=5)]

    @model_validator(mode="after")
    def _uniq(self):
        if len({c.value for c in self.choices}) != len(self.choices):
            raise ValueError("duplicate choice values in step '%s'" % self.id)
        return self


class UiAction(Base):
    """Declarative, Muse-published button. The browser can only submit one of these declarations back."""
    id: Annotated[str, StringConstraints(pattern=_SID)]
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    type: Literal["intent"] = "intent"
    intent: Annotated[str, StringConstraints(pattern=_SID)]
    steps: Optional[Annotated[list[UiStep], Field(max_length=3)]] = None
    sensitive: bool = False
    expires_at: Optional[Dt] = None

    @model_validator(mode="after")
    def _check(self):
        low = self.intent.lower()
        if any(low == w or low.startswith(w + "_") or ("_" + w + "_") in low or low.endswith("_" + w) for w in _FORBIDDEN_INTENT):
            raise ValueError("intent '%s' implies an external side-effect (payment/purchase/send/delete…); request it through a sensitive inbox item instead" % self.intent)
        if self.steps and len({s.id for s in self.steps}) != len(self.steps):
            raise ValueError("duplicate step ids")
        return self


class ThreadItem(Item):
    title: Optional[Title] = None
    area: Optional[Area] = None
    template: Optional[TEMPLATES] = None
    status: Optional[Literal["active", "waiting", "paused", "done", "dropped"]] = None
    stage: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]] = None
    stages: Optional[list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]]] = None
    summary: Optional[Text] = None
    next_step: Optional[Text] = None
    bet: Optional[Text] = None                  # research: the one-sentence current bet ("what I am wagering on now, and why"); change it when the direction changes
    basis: Optional[Basis] = None
    ui_actions: Optional[Annotated[list[UiAction], Field(max_length=3)]] = None   # replaces the whole list; [] or null clears


Opt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class InboxItem(Item):
    """Something only the human can decide/confirm. Muse requests; the human answers by click."""
    title: Optional[Title] = None
    detail: Optional[Text] = None
    kind: Optional[Literal["decision", "confirm", "alert", "todo"]] = None
    status: Optional[Literal["open", "acknowledged", "confirmed", "declined", "resolved"]] = None
    sensitive: Optional[bool] = None
    options: Optional[list[Opt]] = None
    choice: Optional[Opt] = None
    area: Optional[Area] = None
    thread: Optional[Id] = None
    due: Optional[Dt] = None
    basis: Optional[Basis] = None


class QueueItem(Linked):
    title: Optional[Title] = None
    status: Optional[Literal["todo", "active", "waiting", "blocked", "done", "dropped", "unknown"]] = None
    priority: Optional[Priority] = None
    order: Optional[int] = None
    project: Optional[Id] = None
    line: Optional[Id] = None                   # research: the `lines` record (a direction/hypothesis) this task serves; must belong to the same thread
    planned_for: Optional[PlanDate] = None      # local calendar day the user plans to do it (NOT a deadline, NOT a reminder)
    time_hint: Optional[Literal["morning", "afternoon", "evening", "tonight"]] = None   # coarse part of day; never a clock time
    note: Optional[Text] = None
    basis: Optional[Basis] = None


class LineItem(Linked):
    """Research only: one direction or hypothesis inside a thread. Lines open, pause and die as evidence arrives; that is normal, not failure.
    `thread` is required. Tasks join a line with queue[].line. A line that merges into another uses `merged_into`."""
    title: Optional[Title] = None
    status: Optional[Literal["active", "parked", "dead", "done"]] = None
    gate: Optional[Text] = None                 # the evidence that decides continue or stop ("C1/C2 results", "baseline logs complete")
    clarity: Optional[Literal["exploring", "converging", "executing"]] = None   # how well the path is understood; not a percentage
    why: Optional[Text] = None                  # why it is in this status; REQUIRED in practice when parking or killing it (the pivot record)
    order: Optional[int] = None
    note: Optional[Text] = None
    basis: Optional[Basis] = None


class DeadlineItem(Linked):
    title: Optional[Title] = None
    due: Optional[Dt] = None
    status: Optional[Literal["open", "done", "dropped", "unknown"]] = None
    project: Optional[Id] = None
    note: Optional[Text] = None
    basis: Optional[Basis] = None


class ProjectItem(Linked):
    name: Optional[Title] = None
    status: Optional[Literal["active", "planned", "paused", "blocked", "done", "unknown"]] = None
    progress: Optional[Text] = None
    next_step: Optional[Text] = None
    blockers: Optional[Text] = None
    note: Optional[Text] = None
    basis: Optional[Basis] = None


class ScheduleItem(Linked):
    title: Optional[Title] = None
    start: Optional[Dt] = None
    end: Optional[Dt] = None
    location: Optional[Text] = None
    status: Optional[Literal["confirmed", "tentative", "unconfirmed", "cancelled"]] = None
    attendance: Optional[Literal["going", "not_going"]] = None     # the human's own intent; NOT the event's status (cancelled = the event itself was cancelled)
    note: Optional[Text] = None
    basis: Optional[Basis] = None


class AutomationItem(Linked):
    name: Optional[Title] = None
    frequency: Optional[Text] = None
    last_run: Optional[Dt] = None
    next_run: Optional[Dt] = None
    status: Optional[Literal["ok", "running", "failed", "paused", "unknown"]] = None
    kind: Optional[Literal["daily", "weekly", "monthly", "once", "always"]] = None
    note: Optional[Text] = None
    basis: Optional[Basis] = None


class JournalEntry(Base):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    kind: Literal["observed", "planned", "recommended", "decision", "note", "digest", "alert"] = "note"
    title: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] = None
    area: Optional[Area] = None
    thread: Optional[Id] = None


JMsg = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]

# --- Papers: daily reading recommendations (public metadata only; Muse chooses, the human gives light feedback) ---
PAPER_HOSTS = ("arxiv.org", "huggingface.co", "scholar.google.com", "doi.org", "openreview.net", "aclanthology.org", "semanticscholar.org", "paperswithcode.com",
               "alphaxiv.org", "proceedings.mlr.press", "proceedings.neurips.cc", "papers.nips.cc", "ieeexplore.ieee.org", "dl.acm.org", "nature.com", "science.org", "springer.com",
               "sciencedirect.com", "biorxiv.org", "medrxiv.org", "github.com")


def check_paper_url(u: str) -> str:
    from urllib.parse import urlparse
    p = urlparse(u)
    host = (p.hostname or "").lower()
    if p.scheme != "https" or p.username or p.password or len(u) > 300 or not any(host == h or host.endswith("." + h) for h in PAPER_HOSTS):
        raise ValueError("source url must be https, without credentials, on a known paper host (%s)" % ", ".join(PAPER_HOSTS[:6]) + ", ...")
    return u


def check_day(s: str) -> str:
    if not _DATE_RE.match(s):
        raise ValueError("must be a calendar date YYYY-MM-DD")
    try:
        date.fromisoformat(s)
    except ValueError:
        raise ValueError("not a real date")
    return s


PaperUrl = Annotated[str, AfterValidator(check_paper_url)]
DayStr = Annotated[str, AfterValidator(check_day)]


_INVISIBLE = re.compile("[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")


def clean_text(v):
    """Hidden characters (zero-width, bidi overrides, control codes) are a classic way to smuggle text; they have no place in a paper title or abstract."""
    return _INVISIBLE.sub("", v) if isinstance(v, str) else v


class PaperSource(Base):
    name: Literal["arxiv", "huggingface", "scholar", "alphaxiv", "other"]
    url: PaperUrl


class PaperItem(Item):
    """One recommended paper (kind "paper") or a per-day marker (kind "day": "Muse looked and nothing was worth your time").
    Never put email text here: title, authors, abstract and links of the public paper only. The human's Save / Read later / Not relevant is NOT a field here."""
    kind: Optional[Literal["paper", "day"]] = None
    title: Optional[Title] = None
    authors: Optional[list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]]] = Field(default=None, max_length=40)
    published: Optional[DayStr] = None
    updated: Optional[DayStr] = None
    abstract: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=3000)]] = None
    arxiv_id: Optional[Annotated[str, StringConstraints(pattern=r"^(\d{4}\.\d{4,5}|[a-z-]+(\.[A-Z]{2})?/\d{7})(v\d+)?$")]] = None
    doi: Optional[Annotated[str, StringConstraints(pattern=r"^((https?://(dx\.)?doi\.org/)|doi:)?10\.\d{4,9}/\S{1,150}$", max_length=200)]] = None
    sources: Optional[list[PaperSource]] = Field(default=None, max_length=8)
    projects: Optional[list[Id]] = Field(default=None, max_length=4)          # ids of the research threads/projects it matches
    reason: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]] = None
    quote: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]] = None    # a sentence copied from the abstract that supports the reason
    quote_ok: Optional[bool] = None                                            # set by the server: is the quote really in the abstract?
    rank: Optional[int] = Field(default=None, ge=1, le=5)
    rec_date: Optional[DayStr] = None                                          # the local day it is recommended for
    candidates: Optional[int] = Field(default=None, ge=0, le=100000)           # day marker: how many papers were considered
    note: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]] = None

    @field_validator("title", "abstract", "reason", "quote", "note", mode="before")
    @classmethod
    def _clean(cls, v):
        return clean_text(v)

    @field_validator("authors", mode="before")
    @classmethod
    def _clean_authors(cls, v):
        return [clean_text(x) for x in v] if isinstance(v, list) else v


# section -> (model, label field, fields required on create)
SECTIONS = {
    "threads": (ThreadItem, "title", ("area",)),
    "inbox": (InboxItem, "title", ()),
    "queue": (QueueItem, "title", ()),
    "lines": (LineItem, "title", ("thread",)),
    "deadlines": (DeadlineItem, "title", ("due",)),
    "projects": (ProjectItem, "name", ()),
    "schedule": (ScheduleItem, "title", ("start",)),
    "automations": (AutomationItem, "name", ()),
    "papers": (PaperItem, "title", ()),
}


class ActionResult(Base):
    id: int
    status: Literal["completed", "declined", "unable"]
    note: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]] = None


class MuseEvent(Base):
    """Structured evidence Muse adds to a trajectory: what it predicted, what actually happened, a correction, or supporting evidence.
    Keep facts and source references (e.g. "gmail:<message-id>"), never whole emails, and never credentials."""
    event_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")]       # stable: a retry with the same id is ignored
    kind: Literal["prediction", "outcome", "correction", "evidence"]
    ref_action: Optional[int] = None
    section: Optional[Literal["queue", "deadlines", "threads", "inbox", "schedule", "automations"]] = None
    target: Optional[Id] = None
    thread: Optional[Id] = None
    basis: Optional[Literal["user_stated", "external_evidence", "agent_inference"]] = None        # a user's claim is not external evidence
    source: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]] = None
    data: Optional[dict] = None


class WallSet(Base):
    """Which thread the wall monitor shows expanded (presentation only). mode=overview clears it."""
    mode: Literal["overview", "focus"]
    thread: Optional[Id] = None
    task: Optional[Id] = None

    @model_validator(mode="after")
    def _focus_needs_a_thread(self):
        if self.mode == "focus" and not self.thread:
            raise ValueError("mode 'focus' needs a thread id")
        return self


class UpdateRequest(Base):
    focus: Optional[Focus] = None
    wall: Optional[WallSet] = None
    threads: Optional[list[ThreadItem]] = None
    inbox: Optional[list[InboxItem]] = None
    queue: Optional[list[QueueItem]] = None
    lines: Optional[list[LineItem]] = None
    deadlines: Optional[list[DeadlineItem]] = None
    projects: Optional[list[ProjectItem]] = None
    schedule: Optional[list[ScheduleItem]] = None
    automations: Optional[list[AutomationItem]] = None
    papers: Optional[list[PaperItem]] = None
    journal: Optional[Union[JMsg, JournalEntry, list[Union[JMsg, JournalEntry]]]] = None
    heartbeat: Optional[bool] = None
    actions_seen: Optional[int] = None
    action_results: Optional[list[ActionResult]] = Field(default=None, max_length=50)
    events: Optional[list[MuseEvent]] = Field(default=None, max_length=50)
    idempotency_key: Optional[Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]] = None


class ActionRequest(Base):
    """A human click, sent by the protected UI script with the human token."""
    type: Literal["done", "reopen", "set_status", "set_stage", "ack", "confirm", "decline", "resolve", "choose", "ui_action",
                  "not_attending", "attend", "stop_reminding", "resume_reminding", "save", "read_later", "not_relevant", "wall_show", "wall_clear"]
    section: Literal["queue", "deadlines", "threads", "inbox", "schedule", "automations", "papers"]
    id: Id
    params: Optional[dict] = None
    sensitive_ack: bool = False
    request_id: Optional[Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{8,64}$")]] = None


# --- Chronicle -> Dashboard context events (observations only; never instructions) ---
CONTEXT_PLACES = ("home", "office")
# Chronicle's native phone vocabulary -> (canonical type, place). Only Home/Office are stored in v1.
CHRONICLE_NATIVE = {"arrived_home": ("geofence_enter", "home"), "left_home": ("geofence_exit", "home"),
                    "arrived_office": ("geofence_enter", "office"), "left_office": ("geofence_exit", "office")}
CHRONICLE_KNOWN_IGNORED = ("arrived_gym", "left_gym", "woke_up")
_EID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,80}$")]
_TS = Annotated[str, StringConstraints(min_length=20, max_length=40)]


class ContextNative(Base):
    """What the existing iOS Shortcut already sends to ntfy: {"event","device","ts"} (+ optional event_id)."""
    event: Annotated[str, StringConstraints(pattern=r"^[a-z_]{3,30}$")]
    device: Optional[Literal["iphone"]] = None
    ts: _TS
    event_id: Optional[_EID] = None


class ContextCanonical(Base):
    event_id: Optional[_EID] = None
    source: Literal["chronicle"] = "chronicle"
    type: Literal["geofence_enter", "geofence_exit"]
    place: Literal["home", "office"]
    observed_at: _TS


# --- Research observer: one read-only scan of a research repository (observations only) ---
class ResearchScan(Base):
    source: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,40}$")] = "research"
    ok: bool
    error: Optional[Annotated[str, StringConstraints(max_length=400)]] = None
    scanned_at: Annotated[str, StringConstraints(min_length=20, max_length=40)]
    index: Optional[dict] = None
    changes: Optional[dict] = None
    verification: Optional[dict] = None
    thread_map: dict[Annotated[str, StringConstraints(max_length=200)], Annotated[str, StringConstraints(max_length=60)]] = {}
    stale_hours: Annotated[int, Field(ge=1, le=720)] = 36
    duration_s: Optional[float] = None

    @model_validator(mode="after")
    def _ok_needs_index(self):
        if self.ok and (not self.index or not isinstance(self.index.get("experiments"), list) or not isinstance(self.index.get("entries"), list)):
            raise ValueError("an ok scan needs an index with experiments and entries")
        return self


# --- Chronicle computer activity -> daily aggregates (no app names, no domains: only whitelisted categories and spans) ---
WORK_CATEGORIES = ("meeting", "code", "doc", "entertainment", "social", "browsing", "away", "other")


class WorkDay(Base):
    date: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    device: Annotated[str, StringConstraints(pattern=r"^[a-z0-9_-]{1,24}$")]
    first_active: Optional[_TS] = None
    last_active: Optional[_TS] = None
    active_minutes: Annotated[int, Field(ge=0, le=1440)]
    total_samples: Annotated[int, Field(ge=0, le=100000)] = 0
    categories: dict[Literal["meeting", "code", "doc", "entertainment", "social", "browsing", "away", "other"], Annotated[int, Field(ge=0, le=1440)]] = {}
    spans: Annotated[list[tuple[_TS, _TS]], Field(max_length=600)] = []                       # continuous stretches of active computer use

    @field_validator("date")
    @classmethod
    def _real_date(cls, v):
        date.fromisoformat(v); return v


class WorkBatch(Base):
    days: Annotated[list[WorkDay], Field(min_length=1, max_length=62)]


class ComputeGpu(Base):
    name: Annotated[str, StringConstraints(max_length=60)]
    util_pct: Annotated[int, Field(ge=0, le=100)]
    mem_used_mb: Annotated[int, Field(ge=0, le=10_000_000)]
    mem_total_mb: Annotated[int, Field(ge=0, le=10_000_000)]
    temp_c: Optional[Annotated[int, Field(ge=0, le=150)]] = None
    power_w: Optional[Annotated[float, Field(ge=0, le=2000)]] = None


class ComputeJob(Base):
    name: Annotated[str, StringConstraints(max_length=40)]          # process name only, never its arguments
    label: Annotated[str, StringConstraints(max_length=80)] = ""    # the last two path parts of its working directory
    gpu_mem_mb: Annotated[int, Field(ge=0, le=10_000_000)] = 0
    running_min: Annotated[int, Field(ge=0, le=10_000_000)] = 0


class ComputeDisk(Base):
    mount: Annotated[str, StringConstraints(max_length=40)]
    used_pct: Annotated[int, Field(ge=0, le=100)]
    free_gb: Annotated[int, Field(ge=0, le=10_000_000)]


class ComputeHost(Base):
    load1: Annotated[float, Field(ge=0, le=100000)]
    cpus: Annotated[int, Field(ge=1, le=4096)]
    mem_avail_gb: Annotated[float, Field(ge=0, le=100000)]
    mem_total_gb: Optional[Annotated[float, Field(ge=0, le=100000)]] = None
    cpu_pct: Optional[Annotated[int, Field(ge=0, le=100)]] = None


class ComputeReading(Base):
    source: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,40}$")] = "server"
    measured_at: Annotated[str, StringConstraints(min_length=20, max_length=40)]
    gpu: Optional[ComputeGpu] = None
    jobs: Annotated[list[ComputeJob], Field(max_length=8)] = []
    gpu_idle_min: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    disks: Annotated[list[ComputeDisk], Field(max_length=4)] = []
    host: Optional[ComputeHost] = None


class TranscriptSuggestion(Base):
    event_id: Annotated[str, StringConstraints(max_length=64)]
    title: Annotated[str, StringConstraints(max_length=160)]
    start: Annotated[str, StringConstraints(max_length=40)]
    end: Optional[Annotated[str, StringConstraints(max_length=40)]] = None
    fit: Annotated[str, StringConstraints(pattern=r"^(likely|possible)$")]


class TranscriptIn(Base):
    source: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,40}$")] = "transcriber"
    name: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    recorded_at: Annotated[str, StringConstraints(min_length=10, max_length=40)]
    basis: Annotated[str, StringConstraints(pattern=r"^(audio_meta|audio_file|transcript_file|file_name)$")]
    text: Annotated[str, StringConstraints(min_length=1, max_length=800_000)]
    suggestions: Annotated[list[TranscriptSuggestion], Field(max_length=3)] = []


class TranscriptFile(Base):
    label: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    kind: Annotated[str, StringConstraints(pattern=r"^(class|meeting|other)$")] = "class"
    session_date: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    event_id: Optional[Annotated[str, StringConstraints(max_length=64)]] = None
    summary: Optional[Annotated[str, StringConstraints(max_length=4000)]] = None


class TranscriptMerge(Base):
    into: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    summary: Optional[Annotated[str, StringConstraints(max_length=4000)]] = None
