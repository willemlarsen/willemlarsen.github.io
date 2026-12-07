import unittest

from push import PushResult, push_with_retry

PUSH = ["git", "push"]
PULL_REBASE = ["git", "pull", "--rebase"]
RESET = "fatal: unable to access: Connection reset by peer"
TIMED_OUT = "fatal: unable to access: Operation timed out"
PERMISSION_DENIED = (
    "remote: Permission to willemlarsen/willemlarsen.github.io.git denied to someone.\n"
    "fatal: Authentication failed for 'https://github.com/willemlarsen/willemlarsen.github.io.git/'"
)
PROTECTED_BRANCH = "remote: error: GH006: Protected branch update failed.\n ! [remote rejected] main -> main (protected branch hook declined)"
REBASE_CONFLICT = "CONFLICT (content): Merge conflict in notes/index.html\nerror: could not apply 1a2b3c4"
JITTER_DRAW = 0.5


class _FakeGit:
    def __init__(self, push_outcomes, pull_outcomes=()):
        self.push_outcomes = list(push_outcomes)
        self.pull_outcomes = list(pull_outcomes)
        self.commands = []

    def run(self, cmd):
        self.commands.append(cmd)
        if cmd == PUSH:
            return self.push_outcomes.pop(0)
        return self.pull_outcomes.pop(0) if self.pull_outcomes else (0, "")

    def sleep(self, seconds):
        self.commands.append(["sleep", seconds])


def _random():
    return JITTER_DRAW


class PushWithRetryTest(unittest.TestCase):
    def test_a_transient_push_failure_is_retried_up_to_3_times_after_pull_rebase_with_exponential_backoff_and_jitter(self):
        cases = {
            "succeeds on the third attempt": (
                [(1, RESET), (128, TIMED_OUT), (0, "")],
                PushResult(ok=True, attempts=3, last_error=""),
                [PUSH, ["sleep", 15.0], PULL_REBASE, PUSH, ["sleep", 25.0], PULL_REBASE, PUSH],
            ),
            "fails after 1 + 3 retries": (
                [(1, RESET), (1, TIMED_OUT), (1, RESET), (1, "fatal: Operation timed out at last")],
                PushResult(ok=False, attempts=4, last_error="fatal: Operation timed out at last"),
                [PUSH, ["sleep", 15.0], PULL_REBASE, PUSH, ["sleep", 25.0], PULL_REBASE, PUSH,
                 ["sleep", 45.0], PULL_REBASE, PUSH],
            ),
        }
        for name, (push_outcomes, expected_result, expected_commands) in cases.items():
            with self.subTest(name):
                git = _FakeGit(push_outcomes)

                result = push_with_retry(git.run, git.sleep, _random)

                self.assertEqual((result, git.commands), (expected_result, expected_commands))

    def test_a_non_retryable_failure_or_a_failed_pull_rebase_is_not_retried_and_fails_at_once(self):
        cases = {
            "permission denied": (
                [(128, PERMISSION_DENIED), (0, "")],
                [],
                PushResult(ok=False, attempts=1, last_error=PERMISSION_DENIED),
                [PUSH],
            ),
            "protected branch": (
                [(1, PROTECTED_BRANCH), (0, "")],
                [],
                PushResult(ok=False, attempts=1, last_error=PROTECTED_BRANCH),
                [PUSH],
            ),
            "a failed pull --rebase stops at once": (
                [(1, RESET), (0, "")],
                [(1, REBASE_CONFLICT)],
                PushResult(ok=False, attempts=1, last_error=REBASE_CONFLICT),
                [PUSH, ["sleep", 15.0], PULL_REBASE],
            ),
        }
        for name, (push_outcomes, pull_outcomes, expected_result, expected_commands) in cases.items():
            with self.subTest(name):
                git = _FakeGit(push_outcomes, pull_outcomes)

                result = push_with_retry(git.run, git.sleep, _random)

                self.assertEqual((result, git.commands), (expected_result, expected_commands))


if __name__ == "__main__":
    unittest.main()
