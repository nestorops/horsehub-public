"""Verify CLI mechanics with test inputs in temporary directories."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


HUB = Path(__file__).with_name("hub.py").resolve()
JOB = "record-a"
SCOPE = "test-scope-a"
TITLE = "Primary test record"
OWNER = "owner"
WRITER = "writer"
READER = "recipient"
REVIEWER = "reviewer"
VERIFIER = "verifier"


class HubTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.work = self.root / "work"
        self.work.mkdir()

    def command(self, *arguments):
        return [sys.executable, "-X", "utf8", str(HUB), "--work-dir", str(self.work), *arguments]

    def run_hub(self, *arguments, succeeds=True):
        result = subprocess.run(
            self.command(*arguments),
            cwd=self.root,
            capture_output=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
        diagnostic = f"{arguments}: {result.stdout}{result.stderr}"
        if succeeds:
            self.assertEqual(result.returncode, 0, diagnostic)
        else:
            self.assertNotEqual(result.returncode, 0, diagnostic)
            self.assertTrue((result.stdout + result.stderr).strip(), diagnostic)
            self.assertNotIn("Traceback (most recent call last)", result.stderr, diagnostic)
        return result.stdout if succeeds else result.stderr

    def new_arguments(self, job=JOB, scope=SCOPE, title=TITLE):
        return (
            "new", job, "--title", title, "--scope", scope,
            "--acceptance", "acceptance-a",
            "--boundary", "boundary-a", "--actor", OWNER,
        )

    def mutate(self, action, actor, revision, *options, job=JOB, succeeds=True):
        return self.run_hub(
            action, job, "--actor", actor, "--rev", str(revision), *options,
            succeeds=succeeds,
        )

    def show(self, job=JOB):
        return json.loads(self.run_hub("show", job))

    def assert_state(self, revision, status):
        entry = self.show()
        self.assertEqual(entry["revision"], revision)
        self.assertEqual(entry["status"], status)
        self.assertEqual([event["revision"] for event in entry["history"]], list(range(1, revision + 1)))
        return entry

    def open_and_offer(self):
        self.run_hub(*self.new_arguments())
        self.mutate("claim", WRITER, 1)
        self.mutate(
            "handoff", WRITER, 2, "--to", READER,
            "--next", "next-step-a",
            "--evidence", "handoff-evidence-a",
        )

    def receive(self):
        self.mutate("receive", READER, 3, "--evidence", "receipt-evidence-a")

    def accept(self, revision=4):
        self.mutate(
            "review", REVIEWER, revision, "--verdict", "accepted",
            "--evidence", "review-evidence-a",
        )

    def verify(self, revision=5):
        self.mutate("verify", VERIFIER, revision, "--evidence", "verification-evidence-a")

    def race(self, *commands):
        processes = []
        try:
            for arguments in commands:
                processes.append(subprocess.Popen(
                    self.command(*arguments), cwd=self.root, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, encoding="utf-8",
                ))
            outputs = [process.communicate(timeout=20) for process in processes]
            return [process.returncode for process in processes], outputs
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def test_handoff_receipt_review_and_verification_are_distinct(self):
        self.open_and_offer()
        offered = self.assert_state(3, "offered")
        self.mutate("receive", VERIFIER, 3, "--evidence", "receipt-evidence-b", succeeds=False)
        self.mutate("review", READER, 3, "--verdict", "accepted", "--evidence", "review-evidence-b", succeeds=False)
        self.assertEqual(self.show(), offered)

        self.receive()
        received = self.assert_state(4, "received")
        self.assertEqual(received["receipt"]["offer_revision"], 3)
        self.assertIsNone(received["review"])
        self.assertIsNone(received["verification"])
        self.mutate("close", OWNER, 4, "--evidence", "receipt-evidence-a", succeeds=False)
        self.mutate("verify", VERIFIER, 4, "--evidence", "receipt-evidence-a", succeeds=False)
        self.mutate("review", WRITER, 4, "--verdict", "accepted", "--evidence", "review-evidence-c", succeeds=False)
        self.mutate("review", READER, 4, "--verdict", "accepted", "--evidence", "review-evidence-c", succeeds=False)
        self.assertEqual(self.show(), received)

        self.accept()
        reviewed = self.assert_state(5, "reviewed")
        self.assertEqual(reviewed["review"]["on_revision"], 4)
        self.mutate("verify", WRITER, 5, "--evidence", "verification-evidence-b", succeeds=False)
        self.mutate("verify", READER, 5, "--evidence", "verification-evidence-c", succeeds=False)
        self.mutate("close", OWNER, 5, "--evidence", "review-evidence-a", succeeds=False)
        self.assertEqual(self.show(), reviewed)

        self.verify()
        verified = self.assert_state(6, "verified")
        self.assertEqual(verified["verification"]["review_revision"], 5)
        self.mutate("close", READER, 6, "--evidence", "close-evidence-b", succeeds=False)
        self.assertEqual(self.show(), verified)
        self.mutate("close", OWNER, 6, "--evidence", "close-evidence-a")
        self.assertEqual(self.assert_state(7, "closed")["history"][:-1], verified["history"])

    def test_review_requesting_changes_allows_a_new_handoff(self):
        self.open_and_offer()
        self.receive()
        self.mutate(
            "review", REVIEWER, 4, "--verdict", "changes",
            "--evidence", "change-request-evidence",
        )
        changes = self.assert_state(5, "changes")
        self.mutate("verify", VERIFIER, 5, "--evidence", "verification-evidence-a", succeeds=False)
        self.mutate(
            "handoff", changes["holder"], 5, "--to", VERIFIER,
            "--next", "next-step-b", "--evidence", "handoff-evidence-b",
        )
        offered = self.assert_state(6, "offered")
        self.assertIsNone(offered["receipt"])
        self.assertIsNone(offered["review"])
        self.assertEqual(offered["history"][:-1], changes["history"])

    def test_resuming_after_an_uncertain_receipt_does_not_record_it_twice(self):
        self.open_and_offer()
        self.assertIn(JOB, self.run_hub("find", "primary test"))
        self.assert_state(3, "offered")
        self.receive()

        self.mutate("receive", READER, 3, "--evidence", "receipt-evidence-a", succeeds=False)
        received = self.assert_state(4, "received")
        receipt_events = [event for event in received["history"] if event["action"] == "receive"]
        self.assertEqual(len(receipt_events), 1)
        self.accept(4)
        self.assert_state(5, "reviewed")

    def test_challenge_keeps_receipt_and_requires_new_review_and_verification(self):
        self.open_and_offer()
        self.receive()
        self.accept()
        self.verify()
        verified = self.assert_state(6, "verified")
        self.mutate("challenge", "challenger", 6, "--evidence", "challenge-evidence")
        challenged = self.assert_state(7, "received")
        self.assertEqual(challenged["receipt"], verified["receipt"])
        self.assertIsNone(challenged["review"])
        self.assertIsNone(challenged["verification"])
        self.assertEqual(challenged["history"][:-1], verified["history"])
        self.mutate("close", OWNER, 7, "--evidence", "verification-evidence-a", succeeds=False)
        self.assertEqual(self.show(), challenged)
        self.accept(7)
        self.verify(8)
        self.assert_state(9, "verified")

    def test_corrected_brief_reopens_work_and_preserves_earlier_evidence(self):
        self.open_and_offer()
        self.receive()
        received = self.assert_state(4, "received")
        options = (
            "--acceptance", "acceptance-b",
            "--boundary", "boundary-b",
            "--evidence", "correction-evidence",
        )
        self.mutate("correct", READER, 4, *options, succeeds=False)
        self.assertEqual(self.show(), received)
        self.mutate("correct", OWNER, 4, *options)
        corrected = self.assert_state(5, "open")
        self.assertEqual(corrected["acceptance"], "acceptance-b")
        self.assertEqual(corrected["boundary"], "boundary-b")
        self.assertEqual(corrected["history"][:-1], received["history"])
        for field in ("holder", "offer", "receipt", "review", "verification"):
            self.assertIsNone(corrected[field], field)
        self.mutate("receive", READER, 5, "--evidence", "receipt-evidence-b", succeeds=False)
        self.mutate("claim", VERIFIER, 5)
        self.assertEqual(self.assert_state(6, "active")["holder"], VERIFIER)

    def test_pause_blocks_writes_from_the_old_holder_until_owner_corrects(self):
        self.open_and_offer()
        self.mutate("pause", READER, 3, "--evidence", "pause-evidence-b", succeeds=False)
        self.mutate("pause", OWNER, 3, "--evidence", "pause-evidence-a")
        paused = self.assert_state(4, "paused")
        self.mutate("claim", WRITER, 4, succeeds=False)
        self.mutate("receive", READER, 4, "--evidence", "receipt-evidence-b", succeeds=False)
        self.assertEqual(self.show(), paused)
        self.mutate("correct", OWNER, 4, "--evidence", "correction-evidence")
        self.assert_state(5, "open")

    def test_stale_or_invalid_mutations_leave_the_record_available_to_retry(self):
        self.run_hub(*self.new_arguments())
        saved = self.assert_state(1, "open")
        self.mutate("claim", WRITER, 0, succeeds=False)
        self.mutate("pause", OWNER, 1, "--evidence", "  ", succeeds=False)
        self.run_hub(*self.new_arguments("../outside"), succeeds=False)
        self.assertEqual(self.show(), saved)
        self.mutate("claim", WRITER, 1)
        active = self.assert_state(2, "active")
        self.mutate("claim", READER, 1, succeeds=False)
        self.assertEqual(self.show(), active)
        self.assertFalse((self.root / "outside.json").exists())

    def test_find_distinguishes_missing_directory_from_no_matches(self):
        self.assertIn("No matching work.", self.run_hub("find", "absent"))
        self.work = self.root / "missing"
        error = self.run_hub("find", "absent", succeeds=False)
        self.assertIn("work directory is missing or inaccessible", error)
        self.assertIn(str(self.work), error)

    def test_board_links_use_the_selected_work_directory(self):
        self.work = self.root / "records #1"
        self.run_hub(*self.new_arguments())
        self.assertIn(f"](records%20%231/{JOB}.json)", self.run_hub("board"))

    def test_scope_conflicts_and_search_survive_retirement(self):
        self.run_hub(*self.new_arguments())
        self.run_hub(*self.new_arguments("record-b", SCOPE.upper(), "Secondary test record"))
        self.run_hub(*self.new_arguments("record-c", "test-scope-b", "Unrelated test record"))
        self.mutate("claim", WRITER, 1)
        self.mutate("claim", READER, 1, job="record-b", succeeds=False)
        self.mutate("claim", READER, 1, job="record-c")
        self.assertIn(JOB, self.run_hub("board"))
        self.assertIn("record-c", self.run_hub("board"))
        self.assertIn(JOB, self.run_hub("find", "primary test"))
        self.assertNotIn(JOB, self.run_hub("find", "absent term"))
        self.mutate("retire", VERIFIER, 2, "--evidence", "retirement-evidence-b", succeeds=False)
        self.mutate("retire", OWNER, 2, "--evidence", "retirement-evidence-a")
        self.assert_state(3, "retired")
        self.assertIn(JOB, self.run_hub("find", "primary test"))
        self.mutate("claim", READER, 1, job="record-b")
        self.assertIn("record-b", self.run_hub("board"))

    def test_concurrent_claims_accept_one_holder(self):
        self.run_hub(*self.new_arguments())
        returns, outputs = self.race(
            ("claim", JOB, "--actor", WRITER, "--rev", "1"),
            ("claim", JOB, "--actor", READER, "--rev", "1"),
        )
        self.assertEqual(returns.count(0), 1, outputs)
        winner = (WRITER, READER)[returns.index(0)]
        self.assertEqual(self.assert_state(2, "active")["holder"], winner)

    def test_concurrent_claims_cannot_assign_one_scope_to_two_records(self):
        other_job = "record-b"
        self.run_hub(*self.new_arguments())
        self.run_hub(*self.new_arguments(other_job, SCOPE, "Secondary test record"))
        returns, outputs = self.race(
            ("claim", JOB, "--actor", WRITER, "--rev", "1"),
            ("claim", other_job, "--actor", READER, "--rev", "1"),
        )
        self.assertEqual(returns.count(0), 1, outputs)
        winner, loser = (JOB, other_job) if returns[0] == 0 else (other_job, JOB)
        self.assertEqual(self.show(winner)["status"], "active")
        self.assertEqual(self.show(loser)["status"], "open")
        self.assertEqual(self.show(loser)["revision"], 1)

    def test_interrupted_replacement_leaves_last_revision_readable_and_releases_lock(self):
        self.run_hub(*self.new_arguments())
        before = self.assert_state(1, "open")
        mark = self.root / "ready-to-replace"
        pause_before_replace = """
import os
from pathlib import Path
import runpy
import sys

mark = Path(sys.argv.pop(1))

def wait_for_parent(*args):
    mark.touch()
    sys.stdin.read()

os.replace = wait_for_parent
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        arguments = self.command("claim", JOB, "--actor", WRITER, "--rev", "1")
        with subprocess.Popen(
            [*arguments[:3], "-c", pause_before_replace, str(mark), *arguments[3:]],
            cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as writer:
            try:
                deadline = time.monotonic() + 10
                while not mark.is_file() and writer.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(mark.is_file(), "the writer did not reach replacement")
                self.assertEqual(self.show(), before)
                self.mutate("claim", READER, 1, succeeds=False)
            finally:
                if writer.poll() is None:
                    writer.kill()
                writer.communicate(timeout=10)
        self.assertEqual(self.show(), before)
        self.mutate("claim", READER, 1)
        self.assertEqual(self.assert_state(2, "active")["holder"], READER)


if __name__ == "__main__":
    unittest.main()
