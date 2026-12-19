"""Passive Claude Code transcript metadata alert. Uses the Python standard library only."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile


FIRST_TAIL = 4 * 1024 * 1024
MARKER = "model_refusal_fallback"
EVENTS = {"PostToolUse", "UserPromptSubmit"}
UNKNOWN = "unknown"
MODEL_ID = re.compile(
    r"claude-(?:(?:opus|sonnet|haiku)(?:[-.][0-9]{1,8})*"
    r"|[0-9](?:[.-][0-9])?-(?:opus|sonnet|haiku)(?:[-.][0-9]{1,8})*)(?:-latest)?"
)
CATEGORIES = {"cyber", "bio", "biology", "chemical", "cbrn", "safety",
              "violence", "weapons", "copyright", "other", "unknown"}
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]{8,23}(?:Z|[+-][0-9]{2}:[0-9]{2})?")


def model_label(value):
    return value if isinstance(value, str) and MODEL_ID.fullmatch(value) else UNKNOWN


def timestamp(value):
    if isinstance(value, str) and STAMP.fullmatch(value):
        try:
            datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
            return value
        except ValueError:
            pass
    return UNKNOWN


def category(value):
    return value if isinstance(value, str) and value in CATEGORIES else UNKNOWN


def explicit(row):
    if row.get("type") == "system" and row.get("subtype") == MARKER:
        return {"kind": "fallback", "from": model_label(row.get("originalModel")),
                "to": model_label(row.get("fallbackModel")),
                "category": category(row.get("apiRefusalCategory")),
                "ts": timestamp(row.get("timestamp"))}
    return None


def document(line):
    if b'"model_refusal_fallback"' not in line and b'"assistant"' not in line:
        return {}
    try:
        row = json.loads(line)
        return row if isinstance(row, dict) else {}
    except (ValueError, RecursionError):
        return {}


def window(stream, offset, end, final_line=False):
    """Yield complete records in the snapshot, skipping a first partial line."""
    stream.seek(offset)
    if offset:
        stream.seek(offset - 1)
        if stream.read(1) != b"\n":
            # The first scan may start in the middle of an old record.
            stream.readline(end - stream.tell())
    while stream.tell() < end:
        before = stream.tell()
        line = stream.readline(end - before)
        if not line:
            break
        if not final_line and not line.endswith(b"\n"):
            stream.seek(before)
            break
        yield document(line)


def find(rows, prefix):
    last = None
    for row in rows:
        mark = explicit(row)
        if mark is not None:
            return mark
        if prefix and row.get("type") == "assistant" and not row.get("isSidechain"):
            message = row.get("message")
            model = message.get("model") if isinstance(message, dict) else None
            if isinstance(model, str) and model and model != "<synthetic>":
                last = None if model.startswith(prefix) else {
                    "kind": "model", "from": UNKNOWN, "to": model_label(model),
                    "category": UNKNOWN, "ts": timestamp(row.get("timestamp"))}
    return last


def messages(mark):
    if mark["kind"] == "fallback":
        summary = "Model fallback recorded: {from} -> {to}; category: {category}; time: {ts}.".format(**mark)
    else:
        summary = ("Model differs from the configured expected prefix: observed {to}; "
                   "original model and cause unknown; time: {ts}.").format(**mark)
    return summary, (summary + " Tell the user. Ask whether to continue permitted work with "
                     "the current model or stop.")


def load_state(path):
    try:
        with path.open(encoding="utf-8") as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (FileNotFoundError, ValueError, RecursionError):
        return {}


def save_state(path, state):
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=str(path.parent),
                                         prefix=path.stem + ".", suffix=".tmp", delete=False) as f:
            temp_path = f.name
            json.dump(state, f)
        os.replace(temp_path, str(path))
    finally:
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)


def try_lock(lock):
    lock.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


def fingerprint(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def notice(payload, state_dir, prefix=""):
    """Both hooks contend for the same per-session lock; closing releases it."""
    if not isinstance(payload, dict):
        return None
    event = payload.get("hook_event_name")
    sid = payload.get("session_id")
    name = payload.get("transcript_path")
    if (not isinstance(event, str) or event not in EVENTS or not isinstance(sid, str)
            or not sid or not isinstance(name, str) or not name or not Path(name).is_file()):
        return None
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    stem = fingerprint(sid)
    cfg = fingerprint(prefix)
    path = state_dir / (stem + ".json")
    with (state_dir / (stem + ".lock")).open("a+b") as lock:
        try_lock(lock)
        st = load_state(path)
        if st.get("notified") is True:
            return None
        with open(name, "rb") as stream:
            end = stream.seek(0, os.SEEK_END)
            start = st.get("offset")
            if type(start) is not int or start < 0:
                start = max(0, end - FIRST_TAIL)
            elif start > end:
                start = 0
            elif st.get("cfg") != cfg:
                start = min(start, max(0, end - FIRST_TAIL))
            mark = find(window(stream, start, end), prefix)
            offset = stream.tell()
        if mark or offset != st.get("offset") or st.get("cfg") != cfg:
            save_state(path, {"offset": offset, "notified": bool(mark), "cfg": cfg})
    if not mark:
        return None
    human, context = messages(mark)
    return {"systemMessage": human, "hookSpecificOutput": {
        "hookEventName": event, "additionalContext": context}}


def scan(path, prefix):
    with path.open("rb") as stream:
        end = stream.seek(0, os.SEEK_END)
        return find(window(stream, 0, end, final_line=True), prefix)


def safe_basename(name):
    return name if re.fullmatch(r"[a-zA-Z0-9_.-]{1,120}\.jsonl", name) else "[file].jsonl"


def scan_all(root):
    if not root.is_dir():
        raise ValueError("not a directory")
    print("Time\tCategory\tOriginal\tFallback\tFile")
    count = 0
    skipped = 0
    for directory, dirs, files in os.walk(str(root), followlinks=False):
        dirs.sort()
        for name in sorted(files):
            if not name.endswith(".jsonl"):
                continue
            path = Path(directory) / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                with path.open("rb") as stream:
                    end = stream.seek(0, os.SEEK_END)
                    for row in window(stream, 0, end, final_line=True):
                        mark = explicit(row)
                        if mark:
                            count += 1
                            print("\t".join([mark["ts"], mark["category"], mark["from"],
                                             mark["to"], safe_basename(name)]))
            except OSError:
                skipped += 1
    print("Total: {}".format(count))
    if skipped:
        print("Unreadable files: {}".format(skipped), file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--scan", metavar="FILE", type=Path, help="show one signal as JSON, or null")
    modes.add_argument("--scan-all", nargs="?", const="~/.claude/projects", metavar="DIR",
                       help="count explicit fallback records in a directory tree")
    args = parser.parse_args()
    prefix = os.environ.get("CLAUDE_EXPECTED_MODEL_PREFIX", "")
    if args.scan is not None or args.scan_all is not None:
        try:
            if args.scan is not None:
                print(json.dumps(scan(args.scan.expanduser(), prefix)))
            else:
                scan_all(Path(args.scan_all).expanduser())
            return 0
        except (OSError, ValueError):
            print("Could not read diagnostic input.", file=sys.stderr)
            return 1
    try:
        data = json.load(sys.stdin.buffer)
        output = notice(data, Path.home() / ".claude" / "hook_state" / "model-fallback-alert", prefix)
        if output is not None:
            print(json.dumps(output))
    except Exception:
        # A failed hook must neither block work nor leak paths or record contents.
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
