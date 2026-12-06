"""Lecture transcripts: observer token writes, Muse token reads and files, idempotent per content hash, redacted, never in the open state."""
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

TOKEN, RTOKEN = "test-token-0123456789abcdef", "research-token-0123456789"
M, R = {"Authorization": "Bearer " + TOKEN}, {"Authorization": "Bearer " + RTOKEN}


@pytest.fixture()
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("MUSE_TOKEN", TOKEN)
    monkeypatch.setenv("MUSE_HUMAN_TOKEN", "human-token-0123456789abcdef")
    monkeypatch.setenv("RESEARCH_TOKEN", RTOKEN)
    from app.main import app
    with TestClient(app) as cl:
        yield cl


def body(text="Today we cover dynamic programming and the knapsack recurrence.", name="recording_4.txt", **kw):
    b = {"name": name, "sha256": hashlib.sha256(text.encode()).hexdigest(), "recorded_at": "2026-11-03T12:18:00-05:00", "basis": "transcript_file", "text": text,
         "suggestions": [{"event_id": "cal-1", "title": "ALG 101 Algorithms", "start": "2026-11-03T11:00:00-05:00", "end": "2026-11-03T12:15:00-05:00", "fit": "likely"}]}
    b.update(kw)
    return b


def put(c, b, headers=R):
    return c.post("/api/transcripts", json=b, headers=headers)


def test_auth_is_split_between_observer_and_muse(c):
    assert c.post("/api/transcripts", json=body()).status_code == 401
    assert put(c, body(), M).status_code == 401                          # Muse cannot ingest
    assert c.get("/api/transcripts").status_code == 401
    assert c.get("/api/transcripts", headers=R).status_code == 401       # the ingest token cannot read the text
    assert c.post("/api/transcripts/t-x/file", json={}, headers=R).status_code == 401


def test_ingest_is_idempotent_and_the_list_has_no_text(c):
    r1 = put(c, body()); r2 = put(c, body())
    assert r1.status_code == 200 and r1.json()["new"] is True and r2.json()["new"] is False and r1.json()["id"] == r2.json()["id"]
    lst = c.get("/api/transcripts", headers=M).json()["transcripts"]
    assert len(lst) == 1 and lst[0]["status"] == "new" and lst[0]["suggestions"][0]["fit"] == "likely"
    assert "text" not in lst[0] and lst[0]["chars"] > 20


def test_get_returns_the_text_and_unknown_is_404(c):
    tid = put(c, body()).json()["id"]
    g = c.get("/api/transcripts/" + tid, headers=M).json()
    assert "knapsack" in g["text"] and g["name"] == "recording_4.txt"
    assert c.get("/api/transcripts/t-nope", headers=M).status_code == 404


def test_filing_and_refiling(c):
    tid = put(c, body()).json()["id"]
    f = {"label": "ALG 101 Algorithms", "kind": "class", "session_date": "2026-11-03", "event_id": "cal-1", "summary": "Dynamic programming; knapsack."}
    r = c.post("/api/transcripts/%s/file" % tid, json=f, headers=M); assert r.status_code == 200
    assert r.json()["status"] == "filed" and r.json()["label"] == "ALG 101 Algorithms" and r.json()["session_date"] == "2026-11-03"
    assert c.get("/api/transcripts?status=new", headers=M).json()["transcripts"] == []
    assert len(c.get("/api/transcripts?status=filed", headers=M).json()["transcripts"]) == 1
    assert c.post("/api/transcripts/%s/file" % tid, json=dict(f, label="BIO 201 Bioinformatics", session_date="2026-11-05"), headers=M).json()["label"] == "BIO 201 Bioinformatics"
    assert c.post("/api/transcripts/t-nope/file", json=f, headers=M).status_code == 404
    assert c.post("/api/transcripts/%s/file" % tid, json=dict(f, session_date="11/03/2026"), headers=M).status_code == 422
    assert c.post("/api/transcripts/%s/file" % tid, json=dict(f, kind="homework"), headers=M).status_code == 422
    assert c.post("/api/transcripts/%s/file" % tid, json=dict(f, surprise=1), headers=M).status_code == 422


def test_the_open_state_has_counts_but_never_the_text_or_the_summary(c):
    tid = put(c, body("SECRET-LECTURE-WORDS " * 5)).json()["id"]; put(c, body("another lecture", name="recording_5.txt"))
    c.post("/api/transcripts/%s/file" % tid, json={"label": "ALG 101 Algorithms", "session_date": "2026-11-03", "summary": "PRIVATE-SUMMARY"}, headers=M)
    st = c.get("/api/state").json()["transcripts"]
    assert st["new"] == 1 and st["filed"] == 1 and st["recent"][0]["label"] == "ALG 101 Algorithms"
    assert "SECRET-LECTURE-WORDS" not in json.dumps(st) and "PRIVATE-SUMMARY" not in json.dumps(st)


def test_secret_looking_strings_are_not_kept(c):
    tid = put(c, body("the key is sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA ok")).json()["id"]
    assert "sk-ant-api03-AAAA" not in c.get("/api/transcripts/" + tid, headers=M).json()["text"]


def test_validation_and_size(c):
    assert put(c, dict(body(), sha256="xyz")).status_code == 422
    assert put(c, dict(body(), text="")).status_code == 422
    assert put(c, dict(body(), basis="guess")).status_code == 422
    assert put(c, dict(body(), surprise=1)).status_code == 422
    assert put(c, dict(body(), suggestions=body()["suggestions"] * 4)).status_code == 422
    assert c.post("/api/transcripts", content=b"x" * (2 * 1024 * 1024 + 10), headers=dict(R, **{"Content-Type": "application/json"})).status_code == 413
    assert c.get("/api/transcripts", headers=M).json()["transcripts"] == []


def test_health_reports_the_api_level(c):
    assert c.get("/api/health").json()["transcripts_api"] >= 1


def two_parts(c, date="2026-10-29", label="ALG 101 Algorithms"):
    a = put(c, body("Part one of the lecture: Dijkstra.", name="recording_2.txt", recorded_at="2026-10-29T11:44:00-04:00")).json()["id"]
    b = put(c, body("Part two of the lecture: ski rental.", name="recording_3.txt", recorded_at="2026-10-29T12:16:00-04:00")).json()["id"]
    f = {"label": label, "session_date": date, "kind": "class", "summary": "one part"}
    for t in (a, b):
        assert c.post("/api/transcripts/%s/file" % t, json=f, headers=M).status_code == 200
    return a, b


def test_merging_the_parts_of_one_class(c):
    a, b = two_parts(c)
    r = c.post("/api/transcripts/%s/merge" % b, json={"into": a, "summary": "Dijkstra, then competitive analysis (ski rental)."}, headers=M)
    assert r.status_code == 200 and r.json()["id"] == a and r.json()["summary"].startswith("Dijkstra") and [p["id"] for p in r.json()["parts"]] == [b]
    lst = {t["id"]: t for t in c.get("/api/transcripts", headers=M).json()["transcripts"]}
    assert lst[b]["merged_into"] == a and "merged_into" not in lst[a]
    g = c.get("/api/transcripts/" + a, headers=M).json()
    assert [p["name"] for p in g["parts"]] == ["recording_2.txt", "recording_3.txt"]                  # the whole class in recording order, the text of each part included
    assert "Dijkstra" in g["parts"][0]["text"] and "ski rental" in g["parts"][1]["text"]
    st = c.get("/api/state").json()["transcripts"]
    assert st["filed"] == 1 and [x["id"] for x in st["recent"]] == [a]                              # one class, not two
    assert c.post("/api/transcripts/%s/merge" % b, json={"into": a}, headers=M).status_code == 200  # idempotent


def test_merge_rules(c):
    a, b = two_parts(c)
    other = put(c, body("A different day entirely.", name="recording_9.txt")).json()["id"]
    m = lambda src, into, h=M: c.post("/api/transcripts/%s/merge" % src, json={"into": into}, headers=h)
    assert m(a, a).status_code == 422                                                              # itself
    assert m(a, "t-nope").status_code == 404 and m("t-nope", a).status_code == 404
    assert m(other, a).status_code == 422                                                          # not filed yet
    c.post("/api/transcripts/%s/file" % other, json={"label": "ALG 101 Algorithms", "session_date": "2026-11-03"}, headers=M)
    assert m(other, a).status_code == 422                                                          # another class date
    c.post("/api/transcripts/%s/file" % other, json={"label": "BIO 201 Bioinformatics", "session_date": "2026-10-29"}, headers=M)
    assert m(other, a).status_code == 422                                                          # another course on the same day
    assert m(b, a, R).status_code == 401 and m(b, a, {}).status_code == 401                         # the ingest token cannot merge
    assert c.post("/api/transcripts/%s/merge" % b, json={"into": a, "surprise": 1}, headers=M).status_code == 422
    assert m(b, a).status_code == 200 and m(a, b).status_code == 422                                # a is the target of b: it cannot be merged into its own part


def test_a_chain_of_merges_stays_flat(c):
    a, b = two_parts(c)
    third = put(c, body("Part three.", name="recording_4.txt", recorded_at="2026-10-29T12:30:00-04:00")).json()["id"]
    c.post("/api/transcripts/%s/file" % third, json={"label": "ALG 101 Algorithms", "session_date": "2026-10-29"}, headers=M)
    assert c.post("/api/transcripts/%s/merge" % a, json={"into": b}, headers=M).status_code == 200    # a joins b ...
    assert c.post("/api/transcripts/%s/merge" % b, json={"into": third}, headers=M).status_code == 200  # ... then b joins third: a follows
    ids = {t["id"]: t.get("merged_into") for t in c.get("/api/transcripts", headers=M).json()["transcripts"]}
    assert ids[a] == third and ids[b] == third and ids[third] is None


def test_unmerge_and_refiling_end_a_merge(c):
    a, b = two_parts(c)
    c.post("/api/transcripts/%s/merge" % b, json={"into": a}, headers=M)
    assert c.post("/api/transcripts/%s/unmerge" % b, headers=M).status_code == 200
    assert "merged_into" not in c.get("/api/transcripts/" + b, headers=M).json() and "parts" not in c.get("/api/transcripts/" + a, headers=M).json()
    assert c.post("/api/transcripts/t-nope/unmerge", headers=M).status_code == 404
    c.post("/api/transcripts/%s/merge" % b, json={"into": a}, headers=M)
    c.post("/api/transcripts/%s/file" % b, json={"label": "ALG 101 Algorithms", "session_date": "2026-11-03"}, headers=M)     # b was really another day
    assert "merged_into" not in c.get("/api/transcripts/" + b, headers=M).json()
    c.post("/api/transcripts/%s/merge" % b, json={"into": a}, headers=M)                                                       # (422: now different dates)
    c.post("/api/transcripts/%s/file" % b, json={"label": "ALG 101 Algorithms", "session_date": "2026-10-29"}, headers=M)
    c.post("/api/transcripts/%s/merge" % b, json={"into": a}, headers=M)
    c.post("/api/transcripts/%s/file" % a, json={"label": "ALG 101 Algorithms", "session_date": "2026-10-30"}, headers=M)        # the target moved away: its parts are released
    assert "merged_into" not in c.get("/api/transcripts/" + b, headers=M).json()


def test_health_level_two(c):
    assert c.get("/api/health").json()["transcripts_api"] >= 2


HUMAN = {"Authorization": "Bearer human-token-0123456789abcdef"}


def test_lectures_for_the_reader_need_the_human_token(c):
    a, b = two_parts(c)
    assert c.get("/api/lectures").status_code == 401
    assert c.get("/api/lectures", headers=M).status_code == 401 and c.get("/api/lectures", headers=R).status_code == 401      # neither Muse nor the ingest token
    assert c.get("/api/lectures/" + a, headers=M).status_code == 401
    assert c.get("/api/lectures", headers=HUMAN).status_code == 200 and c.get("/api/lectures/" + a, headers=HUMAN).status_code == 200


def test_lectures_overview_groups_by_course_and_hides_merged_parts(c):
    a, b = two_parts(c)
    other = put(c, body("A later class.", name="recording_5.txt", recorded_at="2026-11-05T12:23:00-05:00")).json()["id"]
    c.post("/api/transcripts/%s/file" % other, json={"label": "ALG 101 Algorithms", "session_date": "2026-11-05", "summary": "Topological sort."}, headers=M)
    bio = put(c, body("Bioinformatics.", name="recording_6.txt", recorded_at="2026-11-05T16:50:00-05:00")).json()["id"]
    c.post("/api/transcripts/%s/file" % bio, json={"label": "BIO 201 Bioinformatics", "session_date": "2026-11-05"}, headers=M)
    waiting = put(c, body("Not filed yet.", name="recording_7.txt")).json()["id"]
    c.post("/api/transcripts/%s/merge" % b, json={"into": a, "summary": "Both halves."}, headers=M)
    o = c.get("/api/lectures", headers=HUMAN).json()
    assert [x["label"] for x in o["courses"]] == ["ALG 101 Algorithms", "BIO 201 Bioinformatics"] or [x["label"] for x in o["courses"]] == ["BIO 201 Bioinformatics", "ALG 101 Algorithms"]
    algo = [x for x in o["courses"] if x["label"] == "ALG 101 Algorithms"][0]["sessions"]
    assert [s["session_date"] for s in algo] == ["2026-11-05", "2026-10-29"]                              # newest class first
    merged = algo[1]; assert merged["id"] == a and merged["parts"] == 2 and merged["summary"] == "Both halves." and merged["chars"] > 60
    assert b not in json.dumps(o) and [u["id"] for u in o["unfiled"]] == [waiting]
    assert "knapsack" not in json.dumps(o) and "Dijkstra" not in json.dumps(o)                           # no transcript text in the overview


def test_a_lecture_comes_with_every_part_in_order(c):
    a, b = two_parts(c)
    c.post("/api/transcripts/%s/merge" % b, json={"into": a}, headers=M)
    d = c.get("/api/lectures/" + a, headers=HUMAN).json()
    assert [p["name"] for p in d["parts"]] == ["recording_2.txt", "recording_3.txt"] and "ski rental" in d["parts"][1]["text"]
    assert c.get("/api/lectures/t-nope", headers=HUMAN).status_code == 404
