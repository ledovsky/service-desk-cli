"""sdesk — command-line client for Jira Service Management requests (customer portal side)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .api import ApiError, Client, ConfigError, load_config

OWNERSHIP = {
    "all": "ALL_REQUESTS",
    "mine": "OWNED_REQUESTS",
    "participated": "PARTICIPATED_REQUESTS",
    "approver": "APPROVER",
}
STATUS = {"open": "OPEN_REQUESTS", "closed": "CLOSED_REQUESTS", "all": "ALL_REQUESTS"}


class UsageError(Exception):
    """Bad arguments that only the API data can reveal (unknown desk, ambiguous type...)."""


# --- formatting helpers ----------------------------------------------------


def out_json(data) -> None:
    json.dump(data, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def table(rows: list[list[str]], header: list[str]) -> None:
    if not rows:
        return
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header) - 1)]
    for r in [header, *rows]:
        cells = [str(c).ljust(w) for c, w in zip(r, widths)] + [str(r[-1])]
        print("  ".join(cells).rstrip())


def user(u: dict | None) -> str:
    if not u:
        return "-"
    return u.get("displayName") or u.get("emailAddress") or u.get("accountId", "-")


def date(d: dict | None) -> str:
    if not d:
        return "-"
    iso = d.get("iso8601", "")
    return iso[:16].replace("T", " ") if iso else d.get("friendly", "-")


def field_value(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return ", ".join(field_value(x) for x in v)
    if isinstance(v, dict):
        for k in ("displayName", "name", "value", "text"):
            if k in v:
                return field_value(v[k])
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def request_link(cfg_base: str, r: dict) -> str:
    return (r.get("_links") or {}).get("web") or f"{cfg_base}/browse/{r.get('issueKey')}"


def is_done(r: dict) -> bool:
    return (r.get("currentStatus") or {}).get("statusCategory") == "DONE"


def read_text(text: str | None, file: str | None, what: str) -> str | None:
    if text is not None and file is not None:
        raise UsageError(f"give either --{what} or --{what}-file, not both")
    if file is None:
        return text
    return sys.stdin.read() if file == "-" else Path(file).read_text()


# --- lookups ---------------------------------------------------------------


def resolve_desk(client: Client, ref: str) -> dict:
    desks = client.service_desks()
    for d in desks:
        if ref == d["id"] or ref.upper() == d["projectKey"].upper():
            return d
    low = ref.lower()
    hits = [d for d in desks if low in d["projectName"].lower()]
    if len(hits) == 1:
        return hits[0]
    names = ", ".join(f"{d['projectKey']} ({d['projectName']})" for d in (hits or desks))
    raise UsageError(f"unknown or ambiguous service desk {ref!r}; candidates: {names}")


def resolve_type(client: Client, desk: dict, ref: str) -> dict:
    types = client.request_types(desk["id"])
    for t in types:
        if ref == t["id"] or ref.lower() == t["name"].lower():
            return t
    low = ref.lower()
    hits = [t for t in types if low in t["name"].lower()]
    if len(hits) == 1:
        return hits[0]
    pool = hits or types
    names = "; ".join(f"{t['id']} {t['name']}" for t in pool)
    raise UsageError(f"unknown or ambiguous request type {ref!r} in {desk['projectKey']}: {names}")


# --- commands --------------------------------------------------------------


def cmd_desks(client: Client, args) -> int:
    desks = client.service_desks()
    if args.json:
        out_json(desks)
        return 0
    table([[d["id"], d["projectKey"], d["projectName"]] for d in desks], ["id", "key", "name"])
    return 0


def cmd_types(client: Client, args) -> int:
    desk = resolve_desk(client, args.desk)
    types = client.request_types(desk["id"], search=args.search)
    if args.json:
        out_json(types)
        return 0
    rows = [[t["id"], t["name"], (t.get("description") or "").replace("\n", " ")[:90]] for t in types]
    table(rows, ["id", "name", "description"])
    return 0


def cmd_fields(client: Client, args) -> int:
    desk = resolve_desk(client, args.desk)
    rtype = resolve_type(client, desk, args.type)
    res = client.request_type_fields(desk["id"], rtype["id"])
    if args.json:
        out_json(res)
        return 0
    print(f"{desk['projectKey']} / {rtype['id']} {rtype['name']}")
    rows = []
    for f in res.get("requestTypeFields", []):
        valid = ", ".join(v.get("label", v.get("value", "")) for v in f.get("validValues") or [])
        schema = (f.get("jiraSchema") or {}).get("type", "")
        rows.append([f["fieldId"], "yes" if f.get("required") else "", schema, f.get("name", ""), valid[:80]])
    table(rows, ["field", "required", "type", "name", "valid values"])
    form = client.request_type_form(desk["id"], rtype["id"])
    questions = form_questions(form)
    if questions:
        print("\nForm questions (create --answer KEY=VALUE, KEY is the id or the key):")
        qrows = []
        for qid, q in questions:
            choices = ", ".join(f"{c['id']}:{c['label']}" for c in q.get("choices") or [])
            qrows.append([
                qid,
                q.get("questionKey") or "",
                "yes" if (q.get("validation") or {}).get("rq") else "",
                FORM_TYPES.get(q.get("type"), q.get("type", "")),
                q.get("label", ""),
                choices,
            ])
        table(qrows, ["id", "key", "required", "type", "label", "choices"])
        if (form.get("design") or {}).get("conditions"):
            print("Some questions are shown only for certain answers; required ones that stay hidden can be skipped.")
    return 0


# Forms question type codes -> readable names.
FORM_TYPES = {
    "ts": "short text", "tl": "long text", "pg": "paragraph", "rt": "rich text",
    "te": "email", "tu": "url", "no": "number",
    "cd": "dropdown", "cs": "single choice", "cm": "multiple choice", "cl": "multi-select",
    "da": "date", "dt": "date-time", "ti": "time",
    "us": "user", "um": "users", "at": "attachment",
}
CHOICE_TYPES = {"cd", "cs", "cm", "cl"}
MULTI_TYPES = {"cm", "cl", "um"}


def form_questions(form: dict | None) -> list[tuple[str, dict]]:
    if not form:
        return []
    qs = (form.get("design") or {}).get("questions") or {}
    return sorted(qs.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else kv[0])


def form_answer(q: dict, value: str) -> dict:
    """Turn a command-line string into a Forms answer for question `q`."""
    t = q.get("type", "")
    if t in CHOICE_TYPES:
        parts = [p.strip() for p in value.split(",")] if t in MULTI_TYPES else [value.strip()]
        ids = []
        for p in parts:
            hit = [c["id"] for c in q.get("choices") or [] if p in (c["id"], c["label"]) or p.lower() == c["label"].lower()]
            if not hit:
                opts = ", ".join(f"{c['id']}:{c['label']}" for c in q.get("choices") or [])
                raise UsageError(f"{q.get('label')}: no choice {p!r}; choices: {opts}")
            ids.append(hit[0])
        return {"choices": ids}
    if t == "rt":
        paras = [p for p in value.split("\n\n")]
        return {"adf": {"type": "doc", "version": 1, "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": p}]} if p else {"type": "paragraph"}
            for p in paras
        ]}}
    if t == "da":
        return {"date": value}
    if t == "ti":
        return {"time": value}
    if t == "dt":
        d, _, tm = value.partition(" ")
        return {"date": d, "time": tm or "00:00"}
    if t in ("us", "um"):
        return {"users": [v.strip() for v in value.split(",")]}
    return {"text": value}


def cmd_list(client: Client, args) -> int:
    desk_id = type_id = None
    if args.desk:
        desk = resolve_desk(client, args.desk)
        desk_id = desk["id"]
        if args.type:
            type_id = resolve_type(client, desk, args.type)["id"]
    elif args.type:
        raise UsageError("--type needs --desk")
    reqs = client.requests(
        ownership=OWNERSHIP[args.owner],
        status=STATUS[args.status],
        desk_id=desk_id,
        type_id=type_id,
        search=args.search,
        limit=args.limit,
    )
    hidden = 0
    if args.status == "open" and not args.include_done:
        kept = [r for r in reqs if not is_done(r)]
        hidden = len(reqs) - len(kept)
        reqs = kept
    if args.json:
        out_json(reqs)
        return 0
    rows = []
    for r in reqs:
        st = r.get("currentStatus") or {}
        rows.append(
            [
                r["issueKey"],
                st.get("status", "-"),
                date(st.get("statusDate")),
                user(r.get("reporter")),
                r.get("summary") or field_value(_field(r, "summary")),
            ]
        )
    table(rows, ["key", "status", "status since", "reporter", "summary"])
    note = f"{len(rows)} request(s)"
    if hidden:
        note += f", {hidden} hidden with a done-category status (--include-done shows them)"
    if args.limit and len(reqs) + hidden >= args.limit:
        note += f"; stopped at --limit {args.limit}"
    print(note)
    return 0


def _field(r: dict, field_id: str):
    for f in r.get("requestFieldValues") or []:
        if f.get("fieldId") == field_id:
            return f.get("value")
    return None


def cmd_view(client: Client, args) -> int:
    r = client.request_detail(args.key)
    comments = client.comments(args.key) if args.comments else []
    if args.json:
        if args.comments:
            r = {**r, "comments": comments}
        out_json(r)
        return 0
    st = r.get("currentStatus") or {}
    desk = r.get("serviceDesk") or {}
    rtype = r.get("requestType") or {}
    print(f"{r['issueKey']}  {r.get('summary', '')}")
    print(f"Link       {request_link(client.config.base, r)}")
    print(f"Desk       {desk.get('projectKey', '-')} ({desk.get('projectName', '-')})")
    print(f"Type       {rtype.get('name', '-')}")
    print(f"Status     {st.get('status', '-')} [{st.get('statusCategory', '-')}] since {date(st.get('statusDate'))}")
    print(f"Reporter   {user(r.get('reporter'))}")
    print(f"Created    {date(r.get('createdDate'))}")
    parts = (r.get("participants") or {}).get("values") or []
    if parts:
        print(f"Participants  {', '.join(user(p) for p in parts)}")
    for sla in (r.get("sla") or {}).get("values") or []:
        cyc = sla.get("ongoingCycle") or {}
        if cyc:
            left = (cyc.get("remainingTime") or {}).get("friendly", "-")
            flag = " BREACHED" if cyc.get("breached") else ""
            print(f"SLA        {sla.get('name')}: {left} left{flag}")
    for f in r.get("requestFieldValues") or []:
        if f.get("fieldId") == "summary":
            continue
        val = field_value(f.get("value"))
        if not val:
            continue
        label = f.get("label") or f.get("fieldId")
        if "\n" in val or len(val) > 80:
            print(f"\n{label}:\n{val.rstrip()}")
        else:
            print(f"{label}: {val}")
    history = (r.get("status") or {}).get("values") or []
    if len(history) > 1:
        print("\nStatus history:")
        for h in reversed(history):
            print(f"  {date(h.get('statusDate'))}  {h.get('status')}")
    if args.comments:
        print()
        print_comments(comments[-args.comments :] if args.comments > 0 else comments)
    return 0


def print_comments(comments: list) -> None:
    if not comments:
        print("No comments.")
        return
    for c in comments:
        vis = "" if c.get("public", True) else " [internal]"
        print(f"--- {date(c.get('created'))}  {user(c.get('author'))}{vis}  (id {c.get('id')})")
        print((c.get("body") or "").rstrip())
        print()


def cmd_comments(client: Client, args) -> int:
    public = internal = None
    if args.public:
        public, internal = True, False
    elif args.internal:
        public, internal = False, True
    comments = client.comments(args.key, public=public, internal=internal)
    if args.last:
        comments = comments[-args.last :]
    if args.json:
        out_json(comments)
        return 0
    print_comments(comments)
    return 0


def cmd_comment(client: Client, args) -> int:
    body = read_text(args.body, args.body_file, "body")
    if not body or not body.strip():
        raise UsageError("empty comment: give --body or --body-file")
    res = client.add_comment(args.key, body, public=not args.internal)
    if args.json:
        out_json(res)
    else:
        print(f"Comment {res.get('id')} added to {args.key}")
    return 0


def cmd_approvals(client: Client, args) -> int:
    apps = client.approvals(args.key)
    if args.json:
        out_json(apps)
        return 0
    if not apps:
        print("No approvals.")
        return 0
    for a in apps:
        decision = a.get("finalDecision", "pending")
        print(f"{a['id']}  {a.get('name', '')}  {decision}  created {date(a.get('createdDate'))}")
        for ap in a.get("approvers") or []:
            print(f"    {user(ap.get('approver'))}: {ap.get('approverDecision', '-')}")
        if a.get("canAnswerApproval"):
            print("    you can answer this approval")
    return 0


def cmd_decide(client: Client, args, decision: str) -> int:
    approval_id = args.approval
    if not approval_id:
        pending = [a for a in client.approvals(args.key) if a.get("canAnswerApproval")]
        if len(pending) != 1:
            raise UsageError(
                f"{len(pending)} approvals you can answer on {args.key}; pass the approval id"
            )
        approval_id = pending[0]["id"]
    res = client.decide_approval(args.key, approval_id, decision)
    if args.json:
        out_json(res)
    else:
        print(f"{args.key}: approval {approval_id} -> {res.get('finalDecision', decision)}")
    return 0


def cmd_transitions(client: Client, args) -> int:
    ts = client.transitions(args.key)
    if args.json:
        out_json(ts)
        return 0
    if not ts:
        print("No transitions available to you.")
        return 0
    table([[t["id"], t["name"]] for t in ts], ["id", "name"])
    return 0


def cmd_transition(client: Client, args) -> int:
    ts = client.transitions(args.key)
    match = [t for t in ts if args.to == t["id"] or args.to.lower() == t["name"].lower()]
    if len(match) != 1:
        avail = "; ".join(f"{t['id']} {t['name']}" for t in ts) or "none"
        raise UsageError(f"no transition {args.to!r} on {args.key}; available: {avail}")
    comment = read_text(args.comment, args.comment_file, "comment")
    client.transition(args.key, match[0]["id"], comment)
    print(f"{args.key}: {match[0]['name']}")
    return 0


def cmd_create(client: Client, args) -> int:
    desk = resolve_desk(client, args.desk)
    rtype = resolve_type(client, desk, args.type)
    fields: dict = {"summary": args.summary}
    desc = read_text(args.description, args.description_file, "description")
    if desc:
        fields["description"] = desc
    for item in args.field or []:
        k, sep, v = item.partition("=")
        if not sep:
            raise UsageError(f"--field wants name=value, got {item!r}")
        fields[k] = v
    for item in args.field_json or []:
        k, sep, v = item.partition("=")
        if not sep:
            raise UsageError(f"--field-json wants name=JSON, got {item!r}")
        try:
            fields[k] = json.loads(v)
        except ValueError as e:
            raise UsageError(f"--field-json {k}: {e}") from None
    answers: dict = {}
    if args.answer or args.answer_json:
        questions = form_questions(client.request_type_form(desk["id"], rtype["id"]))
        if not questions:
            raise UsageError(f"request type {rtype['name']!r} has no form; use --field")

        def find(key: str) -> tuple[str, dict]:
            for qid, q in questions:
                if key == qid or key == q.get("questionKey"):
                    return qid, q
            known = ", ".join(f"{qid}/{q.get('questionKey')}" for qid, q in questions)
            raise UsageError(f"no form question {key!r}; questions: {known}")

        for item in args.answer or []:
            k, sep, v = item.partition("=")
            if not sep:
                raise UsageError(f"--answer wants KEY=VALUE, got {item!r}")
            qid, q = find(k)
            answers[qid] = form_answer(q, v)
        for item in args.answer_json or []:
            k, sep, v = item.partition("=")
            if not sep:
                raise UsageError(f"--answer-json wants KEY=JSON, got {item!r}")
            qid, _ = find(k)
            try:
                answers[qid] = json.loads(v)
            except ValueError as e:
                raise UsageError(f"--answer-json {k}: {e}") from None
    if args.dry_run:
        payload = {"serviceDeskId": desk["id"], "requestTypeId": rtype["id"], "requestFieldValues": fields}
        if answers:
            payload["form"] = {"answers": answers}
        out_json(payload)
        return 0
    res = client.create_request(desk["id"], rtype["id"], fields, answers)
    if args.json:
        out_json(res)
    else:
        print(f"Created {res['issueKey']}  {request_link(client.config.base, res)}")
    return 0


# --- parser ----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="raw JSON output")

    p = argparse.ArgumentParser(
        prog="sdesk",
        description="Jira Service Management requests from the command line (customer side).",
    )
    p.add_argument("--version", action="version", version=f"sdesk {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="command")

    sub.add_parser("desks", parents=[common], help="service desks (portals) you can use")

    s = sub.add_parser("types", parents=[common], help="request types of a service desk")
    s.add_argument("desk", help="desk id, project key or part of its name")
    s.add_argument("--search", help="filter by name")

    s = sub.add_parser("fields", parents=[common], help="fields of a request type (for create)")
    s.add_argument("desk")
    s.add_argument("type", help="request type id or name")

    s = sub.add_parser("list", parents=[common], help="requests, newest first")
    s.add_argument("--desk")
    s.add_argument("--type", help="request type (needs --desk)")
    s.add_argument("--owner", choices=OWNERSHIP, default="all",
                   help="all (default): yours + participated + approver; mine: reported by you")
    s.add_argument("--status", choices=STATUS, default="open")
    s.add_argument("--include-done", action="store_true",
                   help="with --status open, keep requests whose status is in the done category")
    s.add_argument("--search", help="text search")
    s.add_argument("--limit", type=int, default=50)

    s = sub.add_parser("view", parents=[common], help="one request with fields and history")
    s.add_argument("key")
    s.add_argument("-c", "--comments", type=int, nargs="?", const=-1, default=0, metavar="N",
                   help="also print comments (the last N; all without N)")

    s = sub.add_parser("comments", parents=[common], help="comments of a request")
    s.add_argument("key")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--public", action="store_true")
    g.add_argument("--internal", action="store_true")
    s.add_argument("--last", type=int, help="only the last N")

    s = sub.add_parser("comment", parents=[common], help="add a comment")
    s.add_argument("key")
    s.add_argument("--body")
    s.add_argument("--body-file", help="file with the text, - for stdin")
    s.add_argument("--internal", action="store_true", help="internal note (agents only)")

    s = sub.add_parser("approvals", parents=[common], help="approvals of a request")
    s.add_argument("key")
    for name in ("approve", "decline"):
        s = sub.add_parser(name, parents=[common], help=f"{name} an approval you can answer")
        s.add_argument("key")
        s.add_argument("approval", nargs="?", help="approval id (optional when only one is yours)")

    s = sub.add_parser("transitions", parents=[common], help="customer transitions available")
    s.add_argument("key")

    s = sub.add_parser("transition", parents=[common], help="perform a customer transition")
    s.add_argument("key")
    s.add_argument("to", help="transition id or name")
    s.add_argument("--comment")
    s.add_argument("--comment-file")

    s = sub.add_parser("create", parents=[common], help="raise a new request")
    s.add_argument("--desk", required=True)
    s.add_argument("--type", required=True)
    s.add_argument("--summary", required=True)
    s.add_argument("--description")
    s.add_argument("--description-file", help="file with the text, - for stdin")
    s.add_argument("--field", action="append", metavar="NAME=VALUE", help="extra field, string value")
    s.add_argument("--field-json", action="append", metavar="NAME=JSON", help="extra field, JSON value")
    s.add_argument("--answer", action="append", metavar="KEY=VALUE",
                   help="form answer; KEY is the question id or key, choices by id or label (comma-separated for multi)")
    s.add_argument("--answer-json", action="append", metavar="KEY=JSON", help="raw Forms answer object")
    s.add_argument("--dry-run", action="store_true", help="print the payload, create nothing")
    return p


COMMANDS = {
    "desks": cmd_desks,
    "types": cmd_types,
    "fields": cmd_fields,
    "list": cmd_list,
    "view": cmd_view,
    "comments": cmd_comments,
    "comment": cmd_comment,
    "approvals": cmd_approvals,
    "approve": lambda c, a: cmd_decide(c, a, "approve"),
    "decline": lambda c, a: cmd_decide(c, a, "decline"),
    "transitions": cmd_transitions,
    "transition": cmd_transition,
    "create": cmd_create,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        client = Client(load_config())
        return COMMANDS[args.cmd](client, args)
    except ConfigError as e:
        print(f"sdesk: {e}", file=sys.stderr)
        return 2
    except UsageError as e:
        print(f"sdesk: {e}", file=sys.stderr)
        return 1
    except ApiError as e:
        print(f"sdesk: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"sdesk: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
