from dataclasses import dataclass

PUSH = ["git", "push"]
PULL_REBASE = ["git", "pull", "--rebase"]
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


def push_with_retry(run, sleep, random):
    code, stderr = run(PUSH)
    attempts = 1
    while attempts <= RETRIES and failed_transiently(code, stderr):
        sleep(backoff_seconds(attempts - 1, random))
        rebase_code, rebase_stderr = run(PULL_REBASE)
        if rebase_code != 0:
            return PushResult(ok=False, attempts=attempts, last_error=rebase_stderr)
        code, stderr = run(PUSH)
        attempts += 1
    return PushResult(ok=code == 0, attempts=attempts, last_error=stderr)
