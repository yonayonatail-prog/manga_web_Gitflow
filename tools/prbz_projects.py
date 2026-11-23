"""Durable, optional Projects adapter boundary. No GitHub/network dependency in inspection.

An explicitly configured command receives JSON on stdin. It must upsert by panel_id
and deduplicate idempotency_key, and exit zero only after remote acknowledgement.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import time


def queue_update(state):
    payload = {"version": 2, "panels": state["panels"]}
    key = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    old = state.get("projects", {})
    if old.get("idempotency_key") != key:
        state["projects"] = {"idempotency_key": key, "payload": payload,
                             "pending": True, "attempts": 0, "last_error": None}


def deliver(state, sender):
    """Keep the latest snapshot pending on failure; never roll back local inspection."""
    update = state.get("projects")
    if not update or not update["pending"]:
        return True
    update["attempts"] += 1
    try:
        sender({"idempotency_key": update["idempotency_key"], **update["payload"]})
    except Exception as exc:
        update["last_error"] = str(exc)
        return False
    update.update(pending=False, last_error=None)
    return True


def sync_command(args):
    from prbz_manager import event, load_state, root_lock, write_json
    if not args.adapter_command:
        raise ValueError("adapter-command is required")
    root = Path(args.root)
    if not (root / ".prbz" / "state.json").is_file():
        raise ValueError("scan before syncing Projects")

    def sender(payload):
        result = subprocess.run(args.adapter_command, input=json.dumps(payload, ensure_ascii=False),
                                text=True, encoding="utf-8", capture_output=True, timeout=60, shell=False)
        if result.returncode:
            # Adapter stderr may contain credentials; retain only the exit code.
            raise RuntimeError(f"Projects adapter exited {result.returncode}")

    with root_lock(root):
        state = load_state(root)
        pending = state.get("projects", {}).get("pending", False)
        ok = deliver(state, sender)
        if pending:
            event(state, "projects_sync", time.time(), success=ok,
                  idempotency_key=state["projects"]["idempotency_key"],
                  error=state["projects"]["last_error"])
        write_json(root / ".prbz" / "state.json", state)
    print("Projects adapter acknowledged" if ok else "Projects sync failed; saved result remains pending")
    return 0 if ok else 1
