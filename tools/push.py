from dataclasses import dataclass

PUSH = ["git", "push"]
PULL_REBASE = ["git", "pull", "--rebase"]
FETCH = ["git", "fetch", "origin"]
RETRIES = 3
BASE_WAIT_SECONDS = 10
TRANSIENT_MARKERS = ("Connection reset", "timed out")


@dataclass(frozen=True)
class PushResult:
    ok: bool
    attempts: int
    last_error: str


def backoff_seconds(retry, random):
    return BASE_WAIT_SECONDS * 2**retry + random() * BASE_WAIT_SECONDS


def is_transient(stderr):
    return any(marker in stderr for marker in TRANSIENT_MARKERS)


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


def push_with_retry(run, sleep, random, branch="master"):
    result, retryable = push_once(run, attempts=1)
    while retryable and result.attempts <= RETRIES:
        if remote_has_head(run, branch):
            return PushResult(ok=True, attempts=result.attempts, last_error="")
        sleep(backoff_seconds(result.attempts - 1, random))
        result, retryable = rebase_then_push(run, result.attempts)
    return result
