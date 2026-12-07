import random as randomness
import re
import subprocess
import time
from dataclasses import dataclass

PUSH = ["git", "push"]
PULL_REBASE = ["git", "pull", "--rebase"]
FETCH = ["git", "fetch", "origin"]
RETRIES = 3
BASE_WAIT_SECONDS = 10
TRANSIENT_PATTERNS = (
    r"Connection reset",
    r"timed out",
    r"The requested URL returned error: 5[0-9][0-9]",
    r"[(]fetch first[)]",
    r"non-fast-forward",
)


@dataclass(frozen=True)
class PushResult:
    ok: bool
    attempts: int
    last_error: str


def run(cmd):
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return completed.returncode, completed.stderr


def backoff_seconds(retry, random):
    return BASE_WAIT_SECONDS * 2**retry + random() * BASE_WAIT_SECONDS


def is_transient(stderr):
    return any(re.search(pattern, stderr) for pattern in TRANSIENT_PATTERNS)


def failed_transiently(code, stderr):
    return code != 0 and is_transient(stderr)


def push_once(run, attempts):
    code, stderr = run(PUSH)
    return PushResult(ok=code == 0, attempts=attempts, last_error=stderr), failed_transiently(code, stderr)


def rebase_then_push(run, attempts):
    rebase_code, rebase_stderr = run(PULL_REBASE)
    if rebase_code != 0:
        return PushResult(ok=False, attempts=attempts, last_error=rebase_stderr), False
    return push_once(run, attempts + 1)


def head_is_on(branch):
    return ["git", "merge-base", "--is-ancestor", "HEAD", f"origin/{branch}"]


def remote_has_head(run, branch):
    run(FETCH)
    code, _ = run(head_is_on(branch))
    return code == 0


def pushed(attempts):
    return PushResult(ok=True, attempts=attempts, last_error="")


def retry_once(run, sleep, random, branch, attempts):
    if remote_has_head(run, branch):
        return pushed(attempts), False
    sleep(backoff_seconds(attempts - 1, random))
    return rebase_then_push(run, attempts)


def settle_final_ambiguous_failure(run, branch, result):
    return pushed(result.attempts) if remote_has_head(run, branch) else result


def push_with_retry(run=run, sleep=time.sleep, random=randomness.random, branch="master"):
    result, ambiguous = push_once(run, attempts=1)
    while ambiguous and result.attempts <= RETRIES:
        result, ambiguous = retry_once(run, sleep, random, branch, result.attempts)
    return settle_final_ambiguous_failure(run, branch, result) if ambiguous else result
