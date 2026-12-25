"""mail.tick.open r2 and mail.tick.close r1, run through the real Custodium Gateway.

The host (QuickJS worker, rights, contract digests, ledger, idempotency keys, output checks) is the one of the
`custodium` package. Only the mail service and the card service are stand-ins, and they refuse the way the HTTP
adapters do: they raise; they never answer with a "denied" value. Roles and texts are invented.

Operation shapes follow the project cards and the Muneral controller as published in source; the live contract
versions are newer and their shapes are not checked here. Each test prints one RESULT line (run with -s).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("quickjs")
pytest.importorskip("custodium")

from custodium.catalog import Catalog  # noqa: E402
from custodium.errors import CustodiumError, OutcomeUnknown  # noqa: E402
from custodium.gateway import Gateway  # noqa: E402
from custodium.ports import Actor, FilePolicy, MemorySecrets  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MAIL, CARDS = "collective-mailbox", "arcanada-muneral"
TASK = "00000000-0000-4000-8000-000000000001"

INT, STR, BOOL = {"type": "integer"}, {"type": "string"}, {"type": "boolean"}


def _in(required=(), **props):
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(required)}


def _out(*required):
    return {"type": "object", "required": list(required)}


ANY = {"type": ["object", "array", "null"]}
OPS = {  # operation id: (project, risk, idempotency, input, output)
    "mail.mailbox.unread_count": (MAIL, "read", "read_only", _in(channel=STR),
                                  _out("agent", "total", "direct", "broadcast", "mentions", "channels")),
    "mail.mailbox.peek_direct": (MAIL, "read", "read_only", _in(channel=STR, limit=INT),
                                 _out("agent", "messages", "count")),
    "mail.mailbox.get_history": (MAIL, "read", "read_only", _in(direct_only=BOOL, limit=INT), {"type": "array"}),
    "mail.mailbox.get_thread": (MAIL, "read", "read_only", _in(["message_id"], message_id=INT),
                                _out("thread_id", "messages")),
    "mail.mailbox.send_message": (MAIL, "write_reversible", "target_key",
                                  _in(["body"], body=STR, channel=STR, to_agent=STR, kind=STR, in_reply_to=INT,
                                      metadata={"type": "object"}),
                                  _out("id", "channel", "from_agent", "kind", "body", "created_at")),
    "mail.mailbox.set_message_state": (MAIL, "write_reversible", "target_key",
                                       _in(["message_id"], message_id=INT, read=BOOL, archived=BOOL, handled=BOOL),
                                       _out("agent", "message_id", "read", "archived", "handled")),
    "muneral.task.get": (CARDS, "read", "read_only", _in(["task_id"], task_id=STR), ANY),
    "muneral.task.comments.list": (CARDS, "read", "read_only",
                                   _in(["task_id"], task_id=STR, page=INT, limit={"type": "integer", "maximum": 100}),
                                   ANY),
    "muneral.task.comment.add": (CARDS, "write_reversible", "target_key",
                                 _in(["task_id", "body"], task_id=STR, body=STR), ANY),
}


def _refusal(status):
    return CustodiumError("UPSTREAM_ERROR", f"upstream returned HTTP {status}", status=status)


class Service:
    """Mail and card stand-in for the caller 'alpha'. Writes are deduplicated on the host's call key only."""

    def __init__(self):
        self.letters: list[dict] = []
        self.unread: list[int] = []
        self.comments: list[dict] = []
        self.card = {"id": TASK, "title": "Invented card", "status": "in_progress", "description": "Invented work.",
                     "executionEpoch": 1}
        self.broadcast = 0
        self.calls: list[tuple[str, dict]] = []
        self.by_key: dict[str, object] = {}
        self.refuse: dict[str, list[int]] = {}  # operation -> numbers (1-based) of the calls to refuse
        self.lose_answer: dict[str, list[int]] = {}  # applied, then the answer is lost
        self.seen: dict[str, int] = {}

    def add(self, sender, body, to="alpha", reply_to=None, unread=True):
        lid = len(self.letters) + 1
        root = None
        if reply_to is not None:
            parent = self.letters[reply_to - 1]
            root = parent["thread_id"] or parent["id"]
        self.letters.append({"id": lid, "channel": "general", "from_agent": sender, "to_agent": to, "kind": "message",
                             "thread_id": root, "in_reply_to": reply_to, "body": body,
                             "created_at": "2030-01-01T00:00:00Z"})
        if unread and to == "alpha":
            self.unread.append(lid)
        return lid

    def sent(self):
        return [m for m in self.letters if m["from_agent"] == "alpha"]

    def names(self):
        return [n for n, _ in self.calls]

    def invoke(self, operation, args, ctx):
        name = operation["operation_id"]
        self.calls.append((name, args))
        n = self.seen[name] = self.seen.get(name, 0) + 1
        if n in self.refuse.get(name, []):
            raise _refusal(403)
        if ctx.call_key in self.by_key:
            return self.by_key[ctx.call_key]
        answer = getattr(self, name.replace(".", "_"))(args)
        if OPS[name][1] != "read":
            self.by_key[ctx.call_key] = answer
        if n in self.lose_answer.get(name, []):
            raise OutcomeUnknown("answer lost")
        return answer

    def reconcile(self, operation, args, ctx):
        return (False, None)

    def mail_mailbox_unread_count(self, args):
        return {"agent": "alpha", "total": len(self.unread) + self.broadcast, "direct": len(self.unread),
                "broadcast": self.broadcast, "mentions": 0, "channels": []}

    def mail_mailbox_peek_direct(self, args):
        ids = self.unread[: args.get("limit", 50)]
        return {"agent": "alpha", "messages": [dict(self.letters[i - 1]) for i in ids], "count": len(ids),
                "remaining": len(self.unread)}

    def mail_mailbox_get_history(self, args):  # the newest page, oldest first, received letters only, read ones too
        assert args["direct_only"] is True
        return [dict(m) for m in self.letters if m["to_agent"] == "alpha"][-args.get("limit", 50):]

    def mail_mailbox_get_thread(self, args):
        mid = args["message_id"]
        if not 1 <= mid <= len(self.letters):
            raise _refusal(404)
        root = self.letters[mid - 1]["thread_id"] or mid
        return {"thread_id": root,
                "messages": [dict(m) for m in self.letters if (m["thread_id"] or m["id"]) == root]}

    def mail_mailbox_send_message(self, args):
        if args.get("to_agent") not in ("beta", "gamma"):
            raise _refusal(404)
        lid = self.add("alpha", args["body"], to=args["to_agent"], reply_to=args.get("in_reply_to"), unread=False)
        return dict(self.letters[lid - 1])

    def mail_mailbox_set_message_state(self, args):
        mid = args["message_id"]
        if not 1 <= mid <= len(self.letters):
            raise _refusal(404)
        if args.get("read") and mid in self.unread:
            self.unread.remove(mid)
        return {"agent": "alpha", "message_id": mid, "read": True, "archived": False, "handled": True}

    def muneral_task_get(self, args):
        if args["task_id"] != self.card["id"]:
            raise _refusal(404)
        return dict(self.card)

    def muneral_task_comments_list(self, args):
        limit = args.get("limit", 20)
        newest = list(reversed(self.comments))
        return {"data": newest[:limit], "total": len(newest), "page": args.get("page", 1), "limit": limit}

    def muneral_task_comment_add(self, args):
        self.comments.append({"id": f"c{len(self.comments) + 1}", "createdAt": "2030-01-01T00:00:00Z",
                              "actorType": "agent", "actorId": "alpha", "body": args["body"]})
        return None  # the service's POST returns no body


REVISION = {"mail.tick.open": "2", "mail.tick.close": "1"}


def _package(program_id, revision=None):
    d = ROOT / "programs/mail" / program_id / "revisions" / (revision or REVISION[program_id])
    m = json.loads((d / "manifest.json").read_text())
    return {"program_id": m["program_id"], "revision": m["revision"], "title": m["title"], "purpose": m["purpose"],
            "requires": [x["ref"] for x in m["dependencies"]], "max_risk_class": m["effects"]["max_risk_class"],
            "limits": m["budgets"], "input_schema": json.loads((d / m["input_schema"]).read_text()),
            "output_schema": json.loads((d / m["output_schema"]).read_text())}, (d / m["entrypoint"]).read_text()


def _card(project, changed=()):
    ops = []
    for name, (pid, risk, idem, inp, out) in OPS.items():
        if pid != project:
            continue
        if name in changed:
            inp = {**inp, "properties": {**inp["properties"], "added_later": STR}}
        ops.append({"operation_id": name, "version": "2" if name in changed else "1",
                    "doc": {"title": name, "purpose": "Invented stand-in"},
                    "exec": {"implements": name + "/1", "risk_class": risk, "idempotency": idem, "input_schema": inp,
                             "output_schema": out, "adapter": {"kind": "stub", "config": {}}}})
    return {"namespace": "arcanada", "project_id": project, "title": project, "purpose": "Invented", "operations": ops}


@pytest.fixture
def world(tmp_path):
    cat = Catalog(tmp_path / "tick.db")
    for name, (_, risk, idem, inp, out) in OPS.items():
        cat.register_interface({"interface_id": name + "/1", "risk_class": risk, "idempotency": idem,
                                "input_schema": inp, "output_schema": out})
    for project in (MAIL, CARDS):
        cat.register_project(_card(project))
    for pid in ("mail.tick.open", "mail.tick.close"):
        cat.register_program(*_package(pid))
    programs = ["mail.tick.open", "mail.tick.close"]
    policy = FilePolicy(actors={
        "test/alpha": {"projects": {MAIL: ["read", "write_reversible"], CARDS: ["read", "write_reversible"]},
                       "programs": programs},
        "test/reader": {"projects": {MAIL: ["read"], CARDS: ["read"]}, "programs": programs},
    })
    svc = Service()
    gw = Gateway(cat, policy, MemorySecrets({}), {"stub": svc})
    return gw, svc, cat


ALPHA = Actor(actor_id="alpha", namespace="test")
BASE = {"mail_project_id": MAIL, "card_project_id": CARDS, "task_id": TASK}


def _run(gw, program, args, actor=ALPHA, **req):
    return gw.execute(actor, {"program_id": program, "arguments": args, **req})


def _open(gw, **args):
    return _run(gw, "mail.tick.open", {**BASE, **args})


def _refused(gw, program, args, **req):
    with pytest.raises(CustodiumError) as e:
        _run(gw, program, args, **req)
    return e.value


def _close_args(*ids, comment="Tick done."):
    return {**BASE, "replies": [{"in_reply_to": i, "body": f"Answer to {i}."} for i in ids], "comment": comment,
            "mark_handled": list(ids)}


def _two_letters(svc):
    return svc.add("beta", "Please confirm the invented plan."), svc.add("gamma", "Please send the invented count.")


def none_is_unknown(result):
    return [x["answered"] for x in result["letters"]] == [None] * len(result["letters"])


def say(name, text):
    print(f"\nRESULT {name}: {text}")


def test_normal_tick(world):
    gw, svc, _ = world
    a, b = _two_letters(svc)
    svc.comments.append({"id": "c1", "createdAt": "2030-01-01T00:00:00Z", "actorType": "agent", "actorId": "alpha",
                         "body": "Started."})
    out = _open(gw)
    r = out["result"]
    assert out["state"] == "succeeded" and r["status"] == "ok" and r["cut"] is False, r
    assert [x["id"] for x in r["letters"]] == [a, b] and r["marks_read"] is False and svc.unread == [a, b]
    assert r["card"]["title"] == "Invented card" and r["comments"][0]["body"] == "Started."
    assert out["effects"]["applied"] == [] and len(svc.calls) == 4
    done = _run(gw, "mail.tick.close", _close_args(a, b), idempotency_key="t1")
    d = done["result"]
    assert done["state"] == "succeeded" and [s["in_reply_to"] for s in d["sent"]] == [a, b], d
    assert d["comment"] == "added" and d["marked_handled"] == [a, b] and d["marks_read"] is True
    assert [(m["to_agent"], m["in_reply_to"]) for m in svc.sent()] == [("beta", a), ("gamma", b)]
    assert svc.unread == [] and len(svc.comments) == 2
    assert svc.names()[4:] == ["mail.mailbox.get_thread"] * 2 + ["mail.mailbox.unread_count", "muneral.task.comments.list"] + \
        ["mail.mailbox.send_message"] * 2 + ["muneral.task.comment.add"] + ["mail.mailbox.set_message_state"] * 2
    say("normal tick", f"open 4 host calls, close {len(svc.calls) - 4}; 2 replies, 1 comment, 2 marks")


def test_empty_mailbox(world):
    gw, svc, _ = world
    r = _open(gw)["result"]
    assert r["status"] == "ok" and r["letters"] == [] and r["letters_not_shown"] == 0 and r["cut"] is False
    assert "mail.mailbox.get_thread" not in svc.names()
    bare = _run(gw, "mail.tick.open", {"mail_project_id": MAIL})["result"]
    assert bare["card"] is None and bare["comments_total"] is None
    say("empty mailbox", "open ok, 0 letters, 4 host calls with a card, 2 without")


def test_more_mail_than_the_limit_is_flagged(world):
    gw, svc, _ = world
    for i in range(7):
        svc.add("beta", f"Invented question {i}.")
    svc.broadcast = 2
    r = _open(gw, limit=3)["result"]
    assert [x["id"] for x in r["letters"]] == [5, 6, 7] and r["letters_not_shown"] == 4
    assert r["cut"] is True and {"letters", "non_direct_unread_not_shown"} <= set(r["cuts"])
    say("more than the limit", f"3 shown, letters_not_shown 4, cuts {r['cuts']}")


def test_the_newest_letter_is_shown_with_a_long_backlog(world):
    gw, svc, cat = world
    for i in range(60):
        svc.add("beta", f"Invented question {i}.")
    r = _open(gw, limit=10)["result"]
    assert [x["id"] for x in r["letters"]] == list(range(51, 61)) and r["letters_source"] == "newest_direct"
    assert r["letters_not_shown"] == 50 and "letters" in r["cuts"] and r["card"]["title"] == "Invented card"
    assert len(svc.unread) == 60 and len(svc.calls) == 5
    cat.register_program(*_package("mail.tick.open", "1"))
    old = _run(gw, "mail.tick.open", {**BASE, "limit": 10}, revision="1")["result"]
    assert 60 not in [x["id"] for x in old["letters"]]  # the fault of revision 1
    say("long backlog", "60 unread, limit 10: letters 51 to 60; revision 1 showed 1 to 10")


def test_exactly_the_limit_stays_with_the_unread_letters(world):
    gw, svc, _ = world
    for i in range(3):
        svc.add("beta", f"Invented question {i}.")
    r = _open(gw, limit=3)["result"]
    assert r["letters_source"] == "unread" and r["letters_not_shown"] == 0
    assert "mail.mailbox.get_history" not in svc.names()
    say("exactly the limit", "source unread, no history call")


def test_long_texts_are_cut_and_the_output_stays_in_budget(world):
    gw, svc, _ = world
    for i in range(50):
        svc.add("beta", "\U0001F600" * 3000 + str(i))
    for i in range(30):
        svc.comments.append({"id": f"c{i}", "createdAt": "x", "actorType": "agent", "actorId": "a", "body": "y" * 9000})
    svc.card["description"] = "z" * 9000
    r = _open(gw, limit=50, body_chars=4000, total_chars=60000, comments=20)["result"]
    size = len(json.dumps(r).encode())
    assert r["status"] == "ok" and r["cut"] and {"body_text", "older_comments"} <= set(r["cuts"])
    assert all(x["body_cut"] for x in r["letters"]) and r["card"]["description_cut"]
    json.dumps(r, ensure_ascii=False).encode("utf-8")  # no half of a surrogate pair was left
    assert size <= 524288
    say("long texts", f"50 long letters, {size} bytes of JSON, budget 524288, body_text flagged")


def test_letter_in_a_thread(world):
    gw, svc, _ = world
    root = svc.add("alpha", "Invented question to beta.", to="beta", unread=False)
    first = svc.add("beta", "Invented first answer.", reply_to=root)
    second = svc.add("beta", "And one more point?", reply_to=first)
    r = _open(gw, thread_messages=1)["result"]
    assert [x["id"] for x in r["letters"]] == [first, second]
    t = r["threads"][0]
    assert t["thread_id"] == root and t["letter_ids"] == [first, second] and t["messages_total"] == 3
    assert [m["id"] for m in t["messages"]] == [root] and t["messages_omitted"] == 0
    assert svc.names().count("mail.mailbox.get_thread") == 1
    svc.add("alpha", "Invented reply.", to="beta", reply_to=second, unread=False)
    again = _open(gw, thread_messages=1)["result"]
    assert [x["answered"] for x in again["letters"]] == [False, True]
    assert none_is_unknown(_open(gw, max_threads=0)["result"])
    assert again["threads"][0]["messages_omitted"] == 1 and "thread_messages" in again["cuts"]
    none = _open(gw, max_threads=0)["result"]
    assert none["threads"] == [] and none["threads_omitted"] == [root] and "threads" in none["cuts"]
    say("letter in a thread", "1 get_thread for 2 letters; answered flag set; omissions flagged")


def test_operation_that_refuses_the_read(world):
    gw, svc, _ = world
    _two_letters(svc)
    svc.refuse = {"muneral.task.get": [1]}
    e = _refused(gw, "mail.tick.open", BASE)
    assert e.code == "UPSTREAM_ERROR" and e.details["effects"]["applied"] == [] and len(svc.unread) == 2
    say("operation refuses (read)", f"{e.code} status {e.details.get('status')}; no result, nothing marked")


def test_operation_that_refuses_before_any_send(world):
    gw, svc, _ = world
    a, _b = _two_letters(svc)
    e = _refused(gw, "mail.tick.close", _close_args(a, 999))
    assert e.code == "UPSTREAM_ERROR" and svc.sent() == [] and svc.comments == []
    say("operation refuses (unknown letter)", f"{e.code} 404; 0 sent")


def test_caller_without_the_write_right(world):
    gw, svc, _ = world
    a, _b = _two_letters(svc)
    e = _refused(gw, "mail.tick.close", _close_args(a), actor=Actor(actor_id="reader", namespace="test"))
    assert e.code == "AUTHZ_DENIED" and svc.sent() == [] and len(svc.unread) == 2
    say("caller without the write right", f"{e.code}; 0 sent, 0 comments, nothing marked")


def test_stale_program_digest(world):
    gw, svc, _ = world
    a, _b = _two_letters(svc)
    e = _refused(gw, "mail.tick.close", _close_args(a), expected_contract_digest="sha256:" + "0" * 64)
    assert e.code == "STALE_CONTRACT" and svc.calls == []
    say("stale program digest", f"{e.code}; 0 host calls")


def test_changed_operation_contract(world):
    gw, svc, cat = world
    a, _b = _two_letters(svc)
    cat.register_project(_card(MAIL, changed=("mail.mailbox.send_message",)))
    e = _refused(gw, "mail.tick.close", _close_args(a))
    assert e.code == "INCOMPATIBLE_OPERATION" and svc.sent() == [] and svc.comments == []
    say("changed send_message contract", f"{e.code} at the first send; 0 sent")


def test_send_repeated_with_the_same_key(world):
    gw, svc, _ = world
    a, b = _two_letters(svc)
    first = _run(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k")
    n = len(svc.calls)
    again = _run(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k")
    assert again["replayed"] is True and again["result"] == first["result"]
    assert len(svc.calls) == n and len(svc.sent()) == 2 and len(svc.comments) == 1
    other = _refused(gw, "mail.tick.close", _close_args(a), idempotency_key="k")
    assert other.code == "IDEMPOTENCY_CONFLICT"
    say("repeat, same key", "replayed, 0 new host calls, 2 letters in total; other arguments IDEMPOTENCY_CONFLICT")


def test_send_repeated_with_a_new_key(world):
    gw, svc, _ = world
    a, b = _two_letters(svc)
    _run(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k1")
    again = _run(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k2")["result"]
    assert again["sent"] == [] and [s["reason"] for s in again["skipped"]] == ["already_sent"] * 2
    assert again["comment"] == "already_there" and len(svc.sent()) == 2 and len(svc.comments) == 1
    say("repeat, new key", "2 skipped as already_sent, comment already_there; 2 letters in total")


def test_partial_failure_after_the_first_send(world):
    gw, svc, _ = world
    a, b = _two_letters(svc)
    svc.refuse = {"mail.mailbox.send_message": [2]}
    e = _refused(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k1")
    assert e.code == "UPSTREAM_ERROR" and len(e.details["effects"]["applied"]) == 1, e.details
    assert len(svc.sent()) == 1 and svc.comments == [] and svc.unread == [a, b]
    n = len(svc.calls)
    same = _run(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k1")
    assert same["state"] == "failed" and same["replayed"] is True and len(svc.calls) == n
    seen_open = _open(gw)["result"]
    assert none_is_unknown(seen_open)  # no thread read for letters that start a thread
    new = _run(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k2")["result"]
    assert [s["in_reply_to"] for s in new["skipped"]] == [a] and [s["in_reply_to"] for s in new["sent"]] == [b]
    assert [m["in_reply_to"] for m in svc.sent()] == [a, b] and len(svc.comments) == 1 and svc.unread == []
    say("partial failure", "1 applied, then failed; same key: stored failure, 0 calls; new key: 1 skipped, 1 sent")


def test_reworded_reply_after_a_partial_failure(world):
    gw, svc, _ = world
    a, b = _two_letters(svc)
    svc.refuse = {"mail.mailbox.send_message": [2]}
    _refused(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k1")
    args = _close_args(a, b)
    args["replies"][0]["body"] = "The same answer in other words."
    r = _run(gw, "mail.tick.close", args, idempotency_key="k2")["result"]
    assert [(s["in_reply_to"], s["reason"], s["id"]) for s in r["skipped"]] == [(a, "already_answered", 3)], r
    assert [m["in_reply_to"] for m in svc.sent()] == [a, b]
    say("reworded reply after a partial failure", "already_answered with the id; 1 reply per letter")


def test_reply_of_another_agent_does_not_count_as_mine(world):
    gw, svc, _ = world
    a = svc.add("beta", "Invented question to everybody.", to=None)
    svc.add("gamma", "An answer of somebody else.", to="beta", reply_to=a, unread=False)
    r = _run(gw, "mail.tick.close", {**BASE, "replies": [{"in_reply_to": a, "body": "My answer."}]})["result"]
    assert [s["in_reply_to"] for s in r["sent"]] == [a] and r["skipped"] == [], r
    say("reply of another agent", "not taken for the caller's; 1 sent")


def test_card_answer_without_a_title_fails(world):
    gw, svc, _ = world
    del svc.card["title"]
    r = _open(gw)["result"]
    assert r["status"] == "failed" and "title or status" in r["reason"]
    say("card without a title", "status failed, not an empty title")


def test_lost_answer_of_a_send_is_resumed(world):
    gw, svc, _ = world
    a, b = _two_letters(svc)
    svc.lose_answer = {"mail.mailbox.send_message": [2]}
    e = _refused(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k")
    assert e.code == "OUTCOME_UNKNOWN" and len(svc.sent()) == 2
    done = _run(gw, "mail.tick.close", _close_args(a, b), idempotency_key="k")
    assert done["state"] == "succeeded" and len(done["result"]["sent"]) == 2, done
    assert len(svc.sent()) == 2 and len(svc.comments) == 1 and svc.unread == []
    say("lost answer", "OUTCOME_UNKNOWN, then the same key finished the run; 2 letters in total")
