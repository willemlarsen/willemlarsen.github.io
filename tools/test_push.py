import re
import unittest

import push
from push import PushResult, push_with_retry

PUSH = ["git", "push"]
PULL_REBASE = ["git", "pull", "--rebase"]
FETCH = ["git", "fetch", "origin"]
IS_ANCESTOR = ["git", "merge-base", "--is-ancestor", "HEAD", "origin/master"]
CHECK_REMOTE = [FETCH, IS_ANCESTOR]
NOT_ANCESTOR = (1, "")
RESET = "fatal: unable to access: Connection reset by peer"
TIMED_OUT = "fatal: unable to access: Operation timed out"
PERMISSION_DENIED = (
    "remote: Permission to willemlarsen/willemlarsen.github.io.git denied to someone.\n"
    "fatal: Authentication failed for 'https://github.com/willemlarsen/willemlarsen.github.io.git/'"
)
PROTECTED_BRANCH = "remote: error: GH006: Protected branch update failed.\n ! [remote rejected] main -> main (protected branch hook declined)"
REBASE_CONFLICT = "CONFLICT (content): Merge conflict in notes/index.html\nerror: could not apply 1a2b3c4"
JITTER_DRAW = 0.5
REJECTED_TAIL = "error: failed to push some refs to 'https://github.com/willemlarsen/willemlarsen.github.io.git'"
RETRIED = {
    "connection reset": RESET,
    "timed out": TIMED_OUT,
    "HTTP 502": "error: RPC failed; HTTP 502 curl 22 The requested URL returned error: 502",
    "HTTP 503": "fatal: unable to access: The requested URL returned error: 503",
    "fetch first": f" ! [rejected]        master -> master (fetch first)\n{REJECTED_TAIL}",
    "non-fast-forward": f" ! [rejected]        master -> master (non-fast-forward)\n{REJECTED_TAIL}",
}
NOT_RETRIED = {
    "permission denied": "git@github.com: Permission denied (publickey).",
    "repository not found": "remote: Repository not found.\nfatal: repository not found",
    "HTTP 403": "fatal: unable to access: The requested URL returned error: 403",
    "protected branch": f"{PROTECTED_BRANCH}\n{REJECTED_TAIL}",
    "unknown error": "some unknown error",
}
RETRIED_ONCE = [PUSH, *CHECK_REMOTE, ["sleep", 15.0], PULL_REBASE, PUSH]


class _FakeGit:
    def __init__(self, push_outcomes, pull_outcomes=(), ancestor_outcomes=()):
        self.replies = {
            tuple(PUSH): (list(push_outcomes), None),
            tuple(PULL_REBASE): (list(pull_outcomes), (0, "")),
            tuple(IS_ANCESTOR): (list(ancestor_outcomes), NOT_ANCESTOR),
        }
        self.commands = []

    def run(self, cmd):
        self.commands.append(cmd)
        queued, default = self.replies.get(tuple(cmd), ([], (0, "")))
        return queued.pop(0) if queued else default

    def sleep(self, seconds):
        self.commands.append(["sleep", seconds])


def _random():
    return JITTER_DRAW


def _patterns_matched(samples):
    return {pattern for pattern in push.TRANSIENT_PATTERNS if any(re.search(pattern, s) for s in samples)}


def _table_cases():
    cases = {f"retried: {name}": ([(1, stderr), (0, "")], [], PushResult(True, 2, ""), RETRIED_ONCE)
             for name, stderr in RETRIED.items()}
    cases.update({f"not retried: {name}": ([(1, stderr), (0, "")], [], PushResult(False, 1, stderr), [PUSH])
                  for name, stderr in NOT_RETRIED.items()})
    cases["signal-killed pull --rebase stops the run"] = (
        [(1, RESET), (0, "")], [(-9, "")], PushResult(False, 1, ""), [PUSH, *CHECK_REMOTE, ["sleep", 15.0], PULL_REBASE])
    return cases


class PushWithRetryTest(unittest.TestCase):
    def test_a_transient_push_failure_is_retried_up_to_3_times_after_pull_rebase_with_exponential_backoff_and_jitter(self):
        cases = {
            "succeeds on the third attempt": (
                [(1, RESET), (128, TIMED_OUT), (0, "")],
                PushResult(ok=True, attempts=3, last_error=""),
                [PUSH, *CHECK_REMOTE, ["sleep", 15.0], PULL_REBASE, PUSH,
                 *CHECK_REMOTE, ["sleep", 25.0], PULL_REBASE, PUSH],
            ),
            "fails after 1 + 3 retries": (
                [(1, RESET), (1, TIMED_OUT), (1, RESET), (1, "fatal: Operation timed out at last")],
                PushResult(ok=False, attempts=4, last_error="fatal: Operation timed out at last"),
                [PUSH, *CHECK_REMOTE, ["sleep", 15.0], PULL_REBASE, PUSH,
                 *CHECK_REMOTE, ["sleep", 25.0], PULL_REBASE, PUSH,
                 *CHECK_REMOTE, ["sleep", 45.0], PULL_REBASE, PUSH, *CHECK_REMOTE],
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
                [PUSH, *CHECK_REMOTE, ["sleep", 15.0], PULL_REBASE],
            ),
        }
        for name, (push_outcomes, pull_outcomes, expected_result, expected_commands) in cases.items():
            with self.subTest(name):
                git = _FakeGit(push_outcomes, pull_outcomes)

                result = push_with_retry(git.run, git.sleep, _random)

                self.assertEqual((result, git.commands), (expected_result, expected_commands))

    def test_after_a_transient_push_failure_a_remote_that_already_holds_head_counts_as_pushed_and_is_not_pushed_again(self):
        cases = {
            "remote already holds HEAD": (
                [(0, "")],
                PushResult(ok=True, attempts=1, last_error=""),
                [PUSH, *CHECK_REMOTE],
            ),
            "remote does not hold HEAD": (
                [NOT_ANCESTOR],
                PushResult(ok=True, attempts=2, last_error=""),
                [PUSH, *CHECK_REMOTE, ["sleep", 15.0], PULL_REBASE, PUSH],
            ),
            "the check itself errors": (
                [(128, "fatal: Not a valid object name origin/master")],
                PushResult(ok=True, attempts=2, last_error=""),
                [PUSH, *CHECK_REMOTE, ["sleep", 15.0], PULL_REBASE, PUSH],
            ),
        }
        for name, (ancestor_outcomes, expected_result, expected_commands) in cases.items():
            with self.subTest(name):
                git = _FakeGit([(1, RESET), (0, "")], ancestor_outcomes=ancestor_outcomes)

                result = push_with_retry(git.run, git.sleep, _random)

                self.assertEqual((result, git.commands), (expected_result, expected_commands))

    def test_after_the_final_transient_push_failure_a_remote_that_holds_head_counts_as_pushed_and_otherwise_the_final_stderr_is_reported(self):
        final_stderr = "fatal: Operation timed out at last"
        four_failures = [(1, RESET), (1, TIMED_OUT), (1, RESET), (1, final_stderr), (0, "")]
        every_attempt = [PUSH, *CHECK_REMOTE, ["sleep", 15.0], PULL_REBASE, PUSH,
                         *CHECK_REMOTE, ["sleep", 25.0], PULL_REBASE, PUSH,
                         *CHECK_REMOTE, ["sleep", 45.0], PULL_REBASE, PUSH, *CHECK_REMOTE]
        cases = {
            "remote holds HEAD after the final failure": ((0, ""), PushResult(ok=True, attempts=4, last_error="")),
            "remote does not hold HEAD": (NOT_ANCESTOR, PushResult(ok=False, attempts=4, last_error=final_stderr)),
            "the final check itself errors": (
                (128, "fatal: Not a valid object name origin/master"),
                PushResult(ok=False, attempts=4, last_error=final_stderr),
            ),
        }
        for name, (final_check, expected_result) in cases.items():
            with self.subTest(name):
                git = _FakeGit(four_failures, ancestor_outcomes=[NOT_ANCESTOR] * 3 + [final_check])

                result = push_with_retry(git.run, git.sleep, _random)

                self.assertEqual((result, git.commands), (expected_result, every_attempt))


class PushTransientTableTest(unittest.TestCase):
    def test_only_stderr_matching_the_transient_pattern_table_is_retried_and_a_signal_killed_pull_rebase_stops_the_run(self):
        cases = _table_cases()

        outcomes = {}
        for name, (push_outcomes, pull_outcomes, _, _) in cases.items():
            git = _FakeGit(push_outcomes, pull_outcomes)
            outcomes[name] = (push_with_retry(git.run, git.sleep, _random), git.commands)

        for name, (_, _, expected_result, expected_commands) in cases.items():
            with self.subTest(name):
                self.assertEqual(outcomes[name], (expected_result, expected_commands))
        with self.subTest("every table pattern is a retried sample's, none a non-retried one's"):
            self.assertEqual(
                (type(push.TRANSIENT_PATTERNS), _patterns_matched(RETRIED.values()), _patterns_matched(NOT_RETRIED.values())),
                (tuple, set(push.TRANSIENT_PATTERNS), set()),
            )


if __name__ == "__main__":
    unittest.main()
