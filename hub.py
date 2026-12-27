"""Keep local, attributed handoffs that a fresh reader can recover."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import quote


DEFAULT_WORK_DIR = Path(__file__).resolve().parent / "work"
RECORD_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
RESERVED_IDS = {"aux", "con", "nul", "prn"} | {
    f"{device}{number}" for device in ("com", "lpt") for number in range(1, 10)
}
LIVE_FIELDS = ("holder", "offer", "receipt", "review", "verification")
STATES = {
    "open", "active", "offered", "received", "changes", "reviewed",
    "verified", "paused", "closed", "retired",
}


class HubError(Exception):
    """An action could not be completed against the local record."""


def required_text(value):
    value = value.strip()
    if not value:
        raise argparse.ArgumentTypeError("supply nonempty text")
    return value


def record_id(value):
    if len(value) > 100 or value in RESERVED_IDS or not RECORD_ID.fullmatch(value):
        raise argparse.ArgumentTypeError("use a lowercase ID such as map-handoff")
    return value


def positive_revision(value):
    try:
        revision = int(value)
    except ValueError:
        revision = 0
    if revision < 1:
        raise argparse.ArgumentTypeError("use a positive revision number")
    return revision


def identity(text):
    return " ".join(text.casefold().split())


def load_record(path):
    if path.is_symlink():
        raise HubError(f"record must be a local file: {path.name}")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise HubError(f"no work record named {path.stem}") from error
    except (UnicodeError, json.JSONDecodeError) as error:
        raise HubError(f"unreadable work record: {path.name}") from error

    required = {"id", "title", "scope", "acceptance", "boundary", "owner"}
    if (
        not isinstance(record, dict)
        or type(record.get("schema")) is not int
        or record["schema"] != 1
        or record.get("id") != path.stem
        or not RECORD_ID.fullmatch(path.stem)
        or path.stem in RESERVED_IDS
        or not all(isinstance(record.get(field), str) and record[field] for field in required)
        or type(record.get("revision")) is not int
        or record["revision"] < 1
        or not isinstance(record.get("status"), str)
        or record["status"] not in STATES
        or not isinstance(record.get("history"), list)
        or len(record["history"]) != record["revision"]
        or not all(field in record for field in LIVE_FIELDS)
    ):
        raise HubError(f"unsupported or incomplete work record: {path.name}")

    if record["holder"] is not None and not isinstance(record["holder"], str):
        raise HubError(f"invalid holder in {path.name}")
    details = {
        "offer": ("from", "to", "next", "evidence"),
        "receipt": ("actor", "evidence"),
        "review": ("actor", "verdict", "evidence"),
        "verification": ("actor", "evidence"),
    }
    for field, keys in details.items():
        value = record[field]
        if value is not None and (
            not isinstance(value, dict)
            or not all(isinstance(value.get(key), str) and value[key] for key in keys)
        ):
            raise HubError(f"invalid {field} in {path.name}")
    revision_fields = {
        "offer": ("revision",),
        "receipt": ("offer_revision",),
        "review": ("on_revision", "revision"),
        "verification": ("on_revision", "review_revision"),
    }
    for field, keys in revision_fields.items():
        value = record[field]
        if value is not None and not all(
            type(value.get(key)) is int and 1 <= value[key] <= record["revision"] for key in keys
        ):
            raise HubError(f"invalid {field} revision in {path.name}")
    required_at_stage = {
        "active": ("holder",),
        "offered": ("holder", "offer"),
        "received": ("holder", "offer", "receipt"),
        "changes": ("holder", "offer", "receipt", "review"),
        "reviewed": ("holder", "offer", "receipt", "review"),
        "verified": LIVE_FIELDS,
        "closed": ("offer", "receipt", "review", "verification"),
    }
    if any(record[field] is None for field in required_at_stage.get(record["status"], ())):
        raise HubError(f"missing data for {record['status']} work in {path.name}")
    for revision, entry in enumerate(record["history"], start=1):
        if (
            not isinstance(entry, dict)
            or entry.get("revision") != revision
            or not isinstance(entry.get("action"), str)
            or not isinstance(entry.get("actor"), str)
            or not isinstance(entry.get("details"), dict)
        ):
            raise HubError(f"invalid history in {path.name} at revision {revision}")
    return record


def records_in(work_dir):
    try:
        candidates = sorted(work_dir.iterdir())
    except FileNotFoundError:
        if work_dir == DEFAULT_WORK_DIR:
            return
        raise
    for path in candidates:
        if path.match("*.json"):
            yield load_record(path)


@contextmanager
def exclusive_writer(work_dir):
    work_dir.mkdir(parents=True, exist_ok=True)
    lock_path = work_dir / ".horsehub.lock"
    if lock_path.is_symlink():
        raise HubError("the writer lock must be a local file")
    # The file stays in place so writers always lock the same file. The OS
    # releases the advisory lock when the handle closes or the process exits.
    with lock_path.open("a+b") as lock_file:
        lock_file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise HubError("could not acquire the writer lock; reread the record before retrying") from error
        yield


def save_record(path, record):
    scratch = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.stem}-", suffix=".tmp", delete=False,
        ) as file:
            scratch = Path(file.name)
            json.dump(record, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(scratch, path)
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)


def append_event(record, action, actor, details):
    record["revision"] += 1
    record["history"].append({
        "revision": record["revision"],
        "action": action,
        "actor": actor,
        "details": details,
    })


def create_record(args):
    brief = {
        "title": args.title,
        "scope": args.scope,
        "acceptance": args.acceptance,
        "boundary": args.boundary,
    }
    record = {
        "schema": 1,
        "id": args.id,
        **brief,
        "owner": args.actor,
        "revision": 0,
        "status": "open",
        **dict.fromkeys(LIVE_FIELDS),
        "history": [],
    }
    append_event(record, "new", args.actor, brief)
    return record


def require_state(record, *states):
    if record["status"] not in states:
        expected = " or ".join(states)
        raise HubError(f"expected {expected}; {record['id']} is {record['status']}")


def require_actor(actor, expected, role):
    if expected is None or identity(actor) != identity(expected):
        raise HubError(f"only the {role} can record this action")


def require_independent(record, actor):
    offer = record["offer"]
    participants = {identity(offer["from"]), identity(offer["to"])}
    if identity(actor) in participants:
        raise HubError("this action needs a reader independent of both handoff participants")


def claim(record, args):
    require_state(record, "open")
    for other in records_in(args.work_dir):
        if (
            other["id"] != record["id"]
            and other["holder"] is not None
            and identity(other["scope"]) == identity(record["scope"])
        ):
            raise HubError(f"scope is already claimed by {other['id']} ({other['holder']})")
    record.update(status="active", holder=args.actor)
    return {"scope": record["scope"]}


def handoff(record, args):
    require_state(record, "active", "changes")
    require_actor(args.actor, record["holder"], "holder")
    if identity(args.actor) == identity(args.to):
        raise HubError("name a recipient other than the handoff author")
    offer = {
        "from": args.actor,
        "to": args.to,
        "next": args.next,
        "evidence": args.evidence,
        "revision": record["revision"] + 1,
    }
    record.update(status="offered", offer=offer, receipt=None, review=None, verification=None)
    return offer


def receive(record, args):
    require_state(record, "offered")
    offer = record["offer"]
    require_actor(args.actor, offer["to"] if offer else None, "named recipient")
    receipt = {
        "actor": args.actor,
        "offer_revision": offer["revision"],
        "evidence": args.evidence,
    }
    record.update(status="received", receipt=receipt)
    return receipt


def review(record, args):
    require_state(record, "received")
    require_independent(record, args.actor)
    decision = {
        "actor": args.actor,
        "on_revision": record["revision"],
        "revision": record["revision"] + 1,
        "verdict": args.verdict,
        "evidence": args.evidence,
    }
    status = "reviewed" if args.verdict == "accepted" else "changes"
    record.update(status=status, review=decision)
    return decision


def verify(record, args):
    require_state(record, "reviewed")
    require_independent(record, args.actor)
    decision = {
        "actor": args.actor,
        "on_revision": record["revision"],
        "review_revision": record["review"]["revision"],
        "evidence": args.evidence,
    }
    record.update(status="verified", verification=decision)
    return decision


def challenge(record, args):
    if record["status"] in {"closed", "retired"}:
        raise HubError("owner correction must reopen this record before a new challenge")
    previous_status = record["status"]
    if previous_status in {"reviewed", "verified"}:
        record.update(status="received", review=None, verification=None)
    return {"evidence": args.evidence, "previous_status": previous_status}


def reset(record, status):
    record.update(dict.fromkeys(LIVE_FIELDS))
    record["status"] = status


def correct(record, args):
    require_actor(args.actor, record["owner"], "owner")
    changes = {}
    for field in ("acceptance", "boundary"):
        value = getattr(args, field)
        if value is not None:
            changes[field] = {"before": record[field], "after": value}
            record[field] = value
    reset(record, "open")
    return {"evidence": args.evidence, "changes": changes}


def pause(record, args):
    require_actor(args.actor, record["owner"], "owner")
    if record["status"] in {"paused", "closed", "retired"}:
        raise HubError(f"{record['id']} is already {record['status']}")
    reset(record, "paused")
    return {"evidence": args.evidence}


def close(record, args):
    require_actor(args.actor, record["owner"], "owner")
    require_state(record, "verified")
    record.update(status="closed", holder=None)
    return {"evidence": args.evidence}


def retire(record, args):
    require_actor(args.actor, record["owner"], "owner")
    if record["status"] in {"closed", "retired"}:
        raise HubError(f"{record['id']} is already {record['status']}")
    reset(record, "retired")
    return {"evidence": args.evidence}


MUTATIONS = {
    "claim": claim,
    "handoff": handoff,
    "receive": receive,
    "review": review,
    "verify": verify,
    "challenge": challenge,
    "correct": correct,
    "pause": pause,
    "close": close,
    "retire": retire,
}


def mutate(args):
    path = args.work_dir / f"{args.id}.json"
    with exclusive_writer(args.work_dir):
        if args.command == "new":
            if path.exists() or path.is_symlink():
                raise HubError(f"work record {args.id} already exists")
            record = create_record(args)
        else:
            record = load_record(path)
            if args.rev != record["revision"]:
                raise HubError(
                    f"stale revision {args.rev}; {record['id']} is at revision "
                    f"{record['revision']}. Reread before retrying."
                )
            details = MUTATIONS[args.command](record, args)
            append_event(record, args.command, args.actor, details)
        save_record(path, record)
    print(f"{record['id']} revision {record['revision']} {record['status']}")


def inline_markdown(value):
    single_line = " ".join(value.split())
    single_line = single_line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_{}\[\]()#!|])", r"\\\1", single_line)


def board(work_dir):
    lines = ["# horsehub work board", "", "Generated from the work records."]
    sections = (
        ("Current work", STATES - {"closed", "retired"}),
        ("Closed and retired", {"closed", "retired"}),
    )
    records = list(records_in(work_dir))
    try:
        link_directory = Path(os.path.relpath(work_dir))
    except ValueError:
        # A Windows path on a different drive has no relative form.
        link_directory = work_dir.resolve()
    for heading, statuses in sections:
        lines.extend(["", f"## {heading}"])
        matches = [record for record in records if record["status"] in statuses]
        if not matches:
            lines.extend(["", "No work in this section."])
        for record in matches:
            title = inline_markdown(record["title"])
            holder = inline_markdown(record["holder"] or "none")
            record_path = link_directory / f"{record['id']}.json"
            link = record_path.as_uri() if record_path.is_absolute() else quote(record_path.as_posix())
            lines.extend([
                "",
                f"### [{title}]({link})",
                "",
                f"- Status **{record['status']}** · revision {record['revision']} · holder {holder}",
                f"- Scope {inline_markdown(record['scope'])}",
                f"- Acceptance {inline_markdown(record['acceptance'])}",
                f"- Boundary {inline_markdown(record['boundary'])}",
            ])
            if record["offer"] and record["status"] not in {"closed", "retired"}:
                lines.append(f"- Handoff {inline_markdown(record['offer']['next'])}")
            latest = record["history"][-1]
            lines.append(f"- Latest {inline_markdown(latest['action'])} by {inline_markdown(latest['actor'])}")
    return "\n".join(lines)


def find(work_dir, phrase):
    terms = set(re.findall(r"[^\W_]+", phrase.casefold()))
    if not terms:
        raise HubError("search for one or more words")
    matches = []
    for record in records_in(work_dir):
        fields = [record[key] for key in ("id", "title", "scope", "acceptance", "boundary")]
        if record["offer"] and record["status"] not in {"closed", "retired"}:
            fields.append(record["offer"]["next"])
        words = set(re.findall(r"[^\W_]+", " ".join(fields).casefold()))
        if terms <= words:
            matches.append(record)
    matches.sort(key=lambda record: (record["status"] in {"closed", "retired"}, record["id"]))
    if not matches:
        print("No matching work.")
    for record in matches:
        title = " ".join(record["title"].split())
        holder = " ".join((record["holder"] or "none").split())
        print(f"{record['id']} · {record['status']} · revision {record['revision']} · holder {holder} · {title}")


def build_parser():
    parser = argparse.ArgumentParser(
        description="Recover and record local horsehub handoffs.",
        epilog="Actor names attribute entries. Check identities, evidence and permissions at the source.",
    )
    parser.add_argument("--work-dir", type=Path, help="directory containing work records (default: work next to hub.py)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("board", help="print a Markdown board of current and historical work")
    commands.add_parser("find", help="find work by purpose").add_argument("phrase", type=required_text)
    commands.add_parser("show", help="print a complete work record").add_argument("id", type=record_id)

    new = commands.add_parser("new", help="open a work brief at revision 1")
    new.add_argument("id", type=record_id)
    for field in ("title", "scope", "acceptance", "boundary", "actor"):
        new.add_argument(f"--{field}", type=required_text, required=True)

    descriptions = {
        "claim": "claim one open scope",
        "handoff": "offer a result and next move to a named recipient",
        "receive": "record receipt of the offered handoff",
        "review": "record an independent judgment of the received result",
        "verify": "record an independent receiving check of an accepted result",
        "challenge": "record an attributed objection and its evidence",
        "correct": "record an owner correction and reopen the work",
        "pause": "pause work and release its claim",
        "close": "close verified work and release its claim",
        "retire": "stop work without reporting a successful close",
    }
    for verb, description in descriptions.items():
        command = commands.add_parser(verb, help=description, description=description)
        command.add_argument("id", type=record_id)
        command.add_argument("--actor", type=required_text, required=True, help="participant authoring this entry")
        command.add_argument("--rev", type=positive_revision, required=True, help="current revision, as read from the record")
        if verb != "claim":
            command.add_argument("--evidence", type=required_text, required=True, help="attributed observation or usable evidence pointer")
        if verb == "handoff":
            command.add_argument("--to", type=required_text, required=True)
            command.add_argument("--next", type=required_text, required=True)
        if verb == "review":
            command.add_argument("--verdict", choices=("accepted", "changes"), required=True)
        if verb == "correct":
            command.add_argument("--acceptance", type=required_text)
            command.add_argument("--boundary", type=required_text)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.work_dir is None:
            args.work_dir = DEFAULT_WORK_DIR
        elif args.command != "new" and not args.work_dir.is_dir():
            raise HubError(f"work directory is missing or inaccessible: {args.work_dir}")
        if args.command == "board":
            print(board(args.work_dir))
        elif args.command == "find":
            find(args.work_dir, args.phrase)
        elif args.command == "show":
            record = load_record(args.work_dir / f"{args.id}.json")
            print(json.dumps(record, ensure_ascii=True, indent=2))
        else:
            mutate(args)
    except (HubError, OSError) as error:
        print(f"horsehub: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
