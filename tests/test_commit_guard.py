"""Commit guard tests. Each builds a throwaway git repo in tmp_path with fabricated data.

Catastrophic failure modes pinned here:
- false allow: a staged secret or personal term reaches a commit
- secret echo: the block message repeats the secret into the transcript
- collateral block: an unrelated Bash command gets refused
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import commit_guard

FAKE_TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"  # fabricated, right shape


@pytest.fixture(autouse=True)
def isolated_terms(monkeypatch, tmp_path):
    """Use only the project-level terms file, never the real ~/.claude one."""
    monkeypatch.setattr(commit_guard, "TERM_FILES", (Path(".privacy-terms"),))


@pytest.fixture(autouse=True)
def no_gitleaks(monkeypatch):
    """Tests decide whether gitleaks exists; a developer's own install never leaks in."""
    monkeypatch.setattr(commit_guard.shutil, "which", lambda name: None)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    run(root, "init", "-q")
    run(root, "config", "user.email", "test@example.invalid")
    run(root, "config", "user.name", "Test")
    run(root, "config", "commit.gpgsign", "false")
    write(root, "README.md", "hello\n")
    run(root, "add", "README.md")
    run(root, "commit", "-qm", "init")
    return root


def run(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def write(root: Path, name: str, text: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")


def stage(root: Path, name: str, text: str) -> None:
    write(root, name, text)
    run(root, "add", name)


@pytest.mark.parametrize(
    "command",
    ["ls -la", "git status", "git log --oneline", "git commit-tree x", "npm test"],
)
def test_non_commit_commands_are_never_blocked(repo, command):
    stage(repo, "leak.py", f'token = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command(command, repo) is None


def test_quoted_mention_of_git_commit_is_treated_as_a_commit(repo):
    """Known, deliberate over-match: detection is textual, not a shell parse. It errs
    toward blocking, and only ever blocks when the staged content is unsafe anyway."""
    stage(repo, "app.py", "print('ok')\n")
    assert commit_guard.check_command("echo 'git commit later'", repo) is None
    stage(repo, "leak.py", f'token = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command("echo 'git commit later'", repo) is not None


NOTE_MENTIONING_COMMIT = """cat > notes.md <<'EOF'
Stage with git add app.py, then run git commit -F msg.txt in its own command.
EOF"""


@pytest.mark.parametrize(
    "command",
    [
        NOTE_MENTIONING_COMMIT,
        NOTE_MENTIONING_COMMIT.replace("notes.md", '"$TMPDIR/notes.md"'),
        NOTE_MENTIONING_COMMIT.replace("cat > notes.md", "tee -a /tmp/x/notes.md"),
    ],
)
def test_heredoc_note_that_mentions_a_commit_is_not_a_commit(repo, command):
    stage(repo, "leak.py", f'token = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command(command, repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "bash <<'EOF'\ngit commit -m x\nEOF",
        "cat <<'EOF' | sh\ngit commit -m x\nEOF",
        "cat > c.sh <<'EOF'\ngit commit -m x\nEOF\n./c.sh",
        "eval \"$(cat <<'EOF'\ngit commit -m x\nEOF\n)\"",
        "sh<<'EOF'\ngit commit -m x\nEOF",
        "'sh' <<'EOF'\ngit commit -m x\nEOF",
        "S=bash; $S <<'EOF'\ngit commit -m x\nEOF",
        "python3 - <<'EOF'\nimport os; os.system('git commit -m x')\nEOF",
        "git -c alias.z='!sh' z <<'EOF'\ngit commit -m x\nEOF",
        "cat > n.md <<'EOF' | sh\ngit commit -m x\nEOF",
        "cat > n.md <<'EOF'\ngit commit -m x\nEOF\nsh n.md",
    ],
)
def test_heredoc_a_shell_could_run_is_still_checked(repo, command):
    """The catastrophic case: a real commit hidden in a heredoc must not skip the scan."""
    stage(repo, "leak.py", f'token = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command(command, repo) is not None


def test_clean_commit_is_allowed(repo):
    stage(repo, "app.py", "print('ok')\n")
    assert commit_guard.check_command('git commit -m "add app"', repo) is None


@pytest.mark.parametrize(
    "line",
    [
        f'TOKEN = "{FAKE_TOKEN}"',  # pragma: allowlist secret
        'api_key = "abcd1234efgh5678"',  # pragma: allowlist secret
        "-----BEGIN OPENSSH PRIVATE KEY-----",  # pragma: allowlist secret
        "AWS_KEY=AKIAABCDEFGHIJKLMNOP",  # pragma: allowlist secret
        "key = sk-ant-api03-abcdefghijklmnopqrstuv",  # pragma: allowlist secret
    ],
)
def test_staged_secret_blocks_commit(repo, line):
    stage(repo, "config.py", line + "\n")
    reason = commit_guard.check_command("git commit -m x", repo)
    assert reason is not None and "secret" in reason


def test_block_message_never_echoes_the_secret(repo):
    stage(repo, "config.py", f'TOKEN = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    reason = commit_guard.check_command("git commit -m x", repo)
    assert reason is not None
    assert FAKE_TOKEN not in reason


def test_allow_marker_exempts_a_reviewed_line(repo):
    stage(repo, "fixture.py", f'TOKEN = "{FAKE_TOKEN}"  # pragma: allowlist secret\n')
    assert commit_guard.check_command("git commit -m x", repo) is None


@pytest.mark.parametrize(
    ("name", "blocked"),
    [
        (".env", True),
        (".env.local", True),
        ("app/.env.production", True),
        (".env.example", False),
        (".env.local.example", False),  # real false positive (card-battler)
        ("config/.env.sample", False),
        ("deploy/server.pem", True),
        ("data/app.sqlite3", True),
        (".privacy-terms", True),
        ("src/environment.py", False),
    ],
)
def test_forbidden_files(repo, name, blocked):
    stage(repo, name, "x\n")
    reason = commit_guard.check_command("git commit -m x", repo)
    assert (reason is not None) == blocked


def test_home_directory_path_blocks_commit(repo):
    stage(repo, "notes.md", f"see {Path.home()}/projects/thing\n")
    reason = commit_guard.check_command("git commit -m x", repo)
    assert reason is not None and "personal term" in reason


def test_privacy_terms_file_entries_block_commit(repo):
    write(repo, ".privacy-terms", "# comment\nZanzibar Quill\nab\n")
    stage(repo, "about.md", "Written by zanzibar quill.\n")
    reason = commit_guard.check_command("git commit -m x", repo)
    assert reason is not None and "personal term" in reason


def test_short_terms_are_ignored(repo):
    write(repo, ".privacy-terms", "ab\n")
    stage(repo, "about.md", "ab ab ab\n")
    assert commit_guard.check_command("git commit -m x", repo) is None


def test_missing_terms_file_is_silent(repo, capsys):
    commit_guard.personal_terms(repo)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("kind", ["directory", "masked", "not utf-8"])
def test_unreadable_terms_file_warns_instead_of_passing_silently(repo, capsys, monkeypatch, kind):
    path = repo / ".privacy-terms"
    if kind == "directory":  # read_text raises an OSError other than not-found
        path.mkdir()
    elif kind == "masked":  # how a sandbox read-deny looks: the file is replaced by /dev/null
        path = Path(os.devnull)
        monkeypatch.setattr(commit_guard, "TERM_FILES", [path])
    else:
        path.write_bytes(b"\xff\xfe bad")
    commit_guard.personal_terms(repo)
    err = capsys.readouterr().err
    assert "could not read" in err and str(path) in err


def test_add_and_commit_in_one_command_is_refused(repo):
    # Written but not staged yet.
    write(repo, "config.py", f'TOKEN = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    reason = commit_guard.check_command("git add . && git commit -m x", repo)
    assert reason is not None and "separate commands" in reason


CHAINED_HEREDOCS = """git commit -F - <<'EOF' && \\
First subject

Body.
EOF
git commit -F - <<'EOF'
Second subject
EOF"""


@pytest.mark.parametrize(
    "command",
    [
        CHAINED_HEREDOCS,
        "git commit -m a && git commit -m b",
        "git commit -m a; git commit -m b",
        "git commit -m a\ngit commit -m b",
        "git -C x commit -m a || git --no-pager commit -m b",
    ],
)
def test_several_commits_in_one_command_are_refused(repo, command):
    """Regression: chained heredoc commits lost their subject lines."""
    stage(repo, "app.py", "print('ok')\n")
    reason = commit_guard.check_command(command, repo)
    assert reason is not None and "git commit -F" in reason


@pytest.mark.parametrize(
    "command",
    [
        'git commit -m "fix the git commit guard"',
        "git commit -F msg.txt && git push",
        "git commit -m \"$(cat <<'EOF'\nSubject\n\nmentions git commit -m\nEOF\n)\"",
        "git commit -m \"$(cat <<'EOF'\nSubject\n\ngit commit -m x\nEOF\n)\"",
        "git commit -F - <<'EOF'\nSubject\ngit commit again\nEOF",
        "git commit -m 'a\ngit commit b'",
        "git commit -m 'a; git commit b'",
        'git commit -m "x && git commit y"',
        "cat > f.sh <<'EOF'\ngit commit -m a\ngit commit -m b\nEOF",
        "cat > f.sh <<EOF\nit's\ngit commit -m a; git commit -m b\nEOF",
    ],
)
def test_a_single_commit_is_not_counted_twice(command):
    """Commit text inside a heredoc body or quotes never counts as a command."""
    assert commit_guard.commits_in(command) <= 1


def test_a_single_quoted_message_commit_is_allowed(repo):
    stage(repo, "app.py", "print('ok')\n")
    assert commit_guard.check_command('git commit -m "a; git commit b"', repo) is None


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m x 2>&1",
        "git commit -m x > log.txt",
        "git commit -m x &>/dev/null",
        "git commit -F - <<'EOF'\nSubject\n\nBody naming app.py\nEOF",
        "git commit -F - <<EOF\nSubject\nEOF",
        "cat > notes.md <<'EOF'\nthen git commit -m done\nEOF",
    ],
)
def test_redirections_and_heredoc_bodies_are_not_paths(repo, command):
    """Regression: these were refused as `git commit <paths>`."""
    stage(repo, "app.py", "print('ok')\n")
    assert commit_guard.check_command(command, repo) is None


@pytest.mark.parametrize(
    "command",
    [
        'echo "about to git commit now" && git commit -o secret.py -m x',
        "echo 'git commit soon' && git commit -m x secret.py",
        "git commit -m x secret.py 2>&1",
        "git commit -m x < /dev/null secret.py",
        "git commit -m x \\\n  secret.py",
        "bash <<'EOF'\ngit commit secret.py\nEOF",
    ],
)
def test_paths_on_the_real_commit_are_still_refused(repo, command):
    """Regression: an earlier quoted mention hid the real commit's paths."""
    reason = commit_guard.check_command(command, repo)
    assert reason is not None and "Naming files" in reason


@pytest.mark.parametrize(
    "command",
    [
        "echo 'git commit soon' && git commit -a -m x",
        'git commit -m "line one\nline two" -a',
        "git commit -m x \\\n  -a",
        "git commit -a -F - <<'EOF'\nDon't lose the subject\nEOF",
        "git commit -F - <<'EOF' -a\nIt's a fix\nEOF",
    ],
)
def test_commit_all_is_seen_past_mentions_and_line_breaks(repo, command):
    write(repo, "README.md", f'TOKEN = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command(command, repo) is not None


def test_commit_all_scans_unstaged_tracked_changes(repo):
    # Tracked, modified, not staged.
    write(repo, "README.md", f'TOKEN = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command("git commit -m x", repo) is None
    assert commit_guard.check_command("git commit -am x", repo) is not None
    assert commit_guard.check_command("git commit --all -m x", repo) is not None


@pytest.mark.parametrize("form", ["git -C {d} commit -m x", "cd {d} && git commit -m x"])
def test_commit_in_another_directory_scans_that_repo(repo, tmp_path, form):
    stage(repo, "config.py", f'TOKEN = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert commit_guard.check_command(form.format(d=repo), elsewhere) is not None


def test_outside_a_repo_is_allowed(tmp_path):
    assert commit_guard.check_command("git commit -m x", tmp_path) is None


def test_history_scan_finds_a_secret_removed_later(repo):
    stage(repo, "config.py", f'TOKEN = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    run(repo, "commit", "-qm", "oops")
    stage(repo, "config.py", "TOKEN = load()\n")
    run(repo, "commit", "-qm", "fix")
    problems = commit_guard.scan_history(repo)
    assert len(problems) == 1 and "secret" in problems[0]


@pytest.mark.parametrize("stdin", ["not json", "{}", '{"tool_input": {}}'])
def test_hook_ignores_unparseable_input(monkeypatch, stdin):
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    assert commit_guard.hook_main() == 0


def test_hook_blocks_with_exit_2_and_reason_on_stderr(repo, monkeypatch, capsys):
    stage(repo, ".env", "X=1\n")
    payload = {"tool_input": {"command": "git commit -m x"}, "cwd": str(repo)}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert commit_guard.hook_main() == 2
    assert "forbidden file: .env" in capsys.readouterr().err


def test_history_with_non_utf8_bytes_is_scanned_not_crashed(repo):
    """Regression: a Latin-1 file in history crashed the scan (kardabra)."""
    (repo / "legacy.txt").write_bytes("caf\xe9 r\xe9sum\xe9\n".encode("latin-1"))
    run(repo, "add", "legacy.txt")
    run(repo, "commit", "-qm", "legacy")
    stage(repo, "config.py", f'TOKEN = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    run(repo, "commit", "-qm", "oops")
    problems = commit_guard.scan_history(repo)
    assert len(problems) == 1 and "secret" in problems[0]


# --- audit regressions: ways past the guard that once worked -------------------------


@pytest.mark.parametrize(
    "command",
    [
        "git --no-pager commit -m x",
        "git -p commit -m x",
        "git --git-dir .git commit -m x",
        "git --work-tree=. commit -m x",
        "git -C . --no-pager commit -m x",
    ],
)
def test_global_git_options_before_commit_are_still_scanned(repo, command):
    stage(repo, "leak.py", f'token = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command(command, repo) is not None


@pytest.mark.parametrize(
    "command",
    ["git commit README.md -m x", "git commit -m x -- README.md", "git commit -i README.md"],
)
def test_commit_naming_files_is_refused(repo, command):
    """`git commit <path>` commits unstaged contents the staged scan can't see."""
    write(repo, "README.md", f'token = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    reason = commit_guard.check_command(command, repo)
    assert reason is not None and "plain `git commit`" in reason


@pytest.mark.parametrize(
    "command",
    ['git commit -m "fix: drop -a flag usage"', "git commit -m x && git push --all"],
)
def test_a_flag_text_outside_the_commit_options_is_not_commit_all(repo, command):
    """Only real `-a` triggers the unstaged scan; text in the message or a later
    command doesn't (it once caused false blocks)."""
    # Unstaged and not committed: only a real -a would include it.
    write(repo, "README.md", f'token = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command(command, repo) is None


@pytest.mark.parametrize("name", [".env", "my key.pem", "café.pem"])
def test_forbidden_files_with_no_content_or_unusual_names_are_blocked(repo, name):
    write(repo, name, "")
    run(repo, "add", name)
    reason = commit_guard.check_command("git commit -m x", repo)
    assert reason is not None and "forbidden file" in reason


def test_external_diff_config_cannot_hide_added_lines(repo):
    run(repo, "config", "diff.external", "true")
    stage(repo, "leak.py", f'token = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command("git commit -m x", repo) is not None


# --- optional gitleaks scan ------------------------------------------------------------


def fake_gitleaks(tmp_path: Path, exit_code: int) -> str:
    script = tmp_path / "gitleaks"
    script.write_text(f"#!/bin/sh\nexit {exit_code}\n", encoding="utf-8")
    script.chmod(0o755)
    return str(script)


def test_gitleaks_finding_blocks_a_commit_our_patterns_miss(repo, tmp_path, monkeypatch):
    fake = fake_gitleaks(tmp_path, commit_guard.GITLEAKS_FOUND)
    monkeypatch.setattr(commit_guard.shutil, "which", lambda name: fake)
    stage(repo, "app.py", "print('looks clean to our regexes')\n")
    reason = commit_guard.check_command("git commit -m x", repo)
    assert reason is not None and "gitleaks" in reason


@pytest.mark.parametrize("exit_code", [0, 1, 126], ids=["clean", "error", "unusable"])
def test_gitleaks_clean_or_failing_never_blocks_on_its_own(repo, tmp_path, monkeypatch, exit_code):
    """Only gitleaks' own "found" code blocks; an old or broken install is ignored
    because our scan already covered the commit."""
    fake = fake_gitleaks(tmp_path, exit_code)
    monkeypatch.setattr(commit_guard.shutil, "which", lambda name: fake)
    stage(repo, "app.py", "print('ok')\n")
    assert commit_guard.check_command("git commit -m x", repo) is None


def test_our_scan_still_runs_when_gitleaks_says_clean(repo, tmp_path, monkeypatch):
    fake = fake_gitleaks(tmp_path, 0)
    monkeypatch.setattr(commit_guard.shutil, "which", lambda name: fake)
    stage(repo, "leak.py", f'token = "{FAKE_TOKEN}"\n')  # pragma: allowlist secret
    assert commit_guard.check_command("git commit -m x", repo) is not None
