import unittest

from push import PushResult, push_with_retry

PUSH = ["git", "push"]
PULL_REBASE = ["git", "pull", "--rebase"]
RESET = "fatal: unable to access: Connection reset by peer"
TIMED_OUT = "fatal: unable to access: Operation timed out"
JITTER_DRAW = 0.5


class _FakeGit:
    def __init__(self, push_outcomes):
        self.push_outcomes = list(push_outcomes)
        self.commands = []

    def run(self, cmd):
        self.commands.append(cmd)
        if cmd == PUSH:
            return self.push_outcomes.pop(0)
        return 0, ""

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


if __name__ == "__main__":
    unittest.main()
