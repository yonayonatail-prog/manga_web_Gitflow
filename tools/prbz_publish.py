"""Publish only the two progress reports using an isolated temporary Git checkout."""
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile


def git(args, cwd, check=True):
    # Authenticate via gh's existing store, without exporting a bearer token.
    command = ["git", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential", *args]
    with subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          encoding="utf-8", errors="replace", start_new_session=os.name != "nt",
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}) as process:
        try:
            stdout, stderr = process.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            # Git for Windows has wrapper/transport children that can retain pipe handles.
            if os.name == "nt":
                subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                               capture_output=True, timeout=10)
            else:
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate(timeout=10)
            raise RuntimeError(f"git {args[0]} timed out; owned process tree stopped") from None
        result = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    if check and result.returncode:
        raise RuntimeError(f"git {args[0]} failed (exit {result.returncode}); report remains pending")
    return result


def publish(output, config):
    remote, branch = config["repository"], config["branch"]
    if not re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?", remote):
        raise ValueError("repository must be a GitHub HTTPS URL without credentials")
    if not branch.startswith("feature/") or any(x in branch for x in ("..", "@{", "\\", ":", " ")):
        raise ValueError("progress publishing requires a feature/ branch")
    output = Path(output)
    reports = {"docs/prbz-gantt.md": output.read_bytes(),
               "docs/prbz-gantt.json": output.with_suffix(".json").read_bytes()}
    # The user's checkout and index are never used for publication.
    with tempfile.TemporaryDirectory(prefix="prbz-publish-") as temporary:
        checkout = Path(temporary) / "checkout"
        git(["clone", "--quiet", "--filter=blob:none", "--no-checkout", "--depth", "1",
             "--single-branch", "--branch", branch, "--", remote, str(checkout)], temporary)
        git(["sparse-checkout", "set", "--no-cone", "/docs/prbz-gantt.md", "/docs/prbz-gantt.json"], checkout)
        git(["checkout", "--quiet", branch], checkout)
        for relative, data in reports.items():
            destination = checkout / relative
            if not destination.resolve().is_relative_to(checkout.resolve()) or destination.is_symlink():
                raise ValueError("unsafe report destination in remote checkout")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        git(["add", "--", *reports], checkout)
        difference = git(["diff", "--cached", "--quiet"], checkout, check=False)
        if difference.returncode == 0:
            return {"changed": False, "commit": git(["rev-parse", "HEAD"], checkout).stdout.strip()}
        if difference.returncode != 1:
            raise RuntimeError("git diff failed")
        git(["-c", "user.name=" + config["author_name"], "-c", "user.email=" + config["author_email"],
             "commit", "--quiet", "-m", "Update previs progress"], checkout)
        commit = git(["rev-parse", "HEAD"], checkout).stdout.strip()
        # A concurrent branch update is rejected, never force-pushed; the next cycle starts from new HEAD.
        git(["push", "origin", "HEAD:refs/heads/" + branch], checkout)
        return {"changed": True, "commit": commit}
