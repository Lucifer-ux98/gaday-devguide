"""Gaday DevGuide reads a project's git history (gdg/history.py, with dulwich): recent commits, one file's history,
words in commit messages, what one commit changed; the @git/recent.md note and the git_history tool. Git is never run
and nothing in the repository changes. The test repositories are made with dulwich, so git need not be installed."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("dulwich")

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def gdg_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))
    home = tmp_path / "home"                       # the test repositories never see this PC's own git settings
    home.mkdir()
    for var in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(var, str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)


def _commit(repo_dir: Path, files: dict[str, str | None], message: str, who: str = "Ann Dev <ann@example.com>",
            when: int = 1_700_000_000) -> None:
    from dulwich import porcelain
    for rel, text in files.items():
        f = repo_dir / rel
        if text is None:
            porcelain.remove(str(repo_dir), paths=[str(f)])
            continue
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        porcelain.add(str(repo_dir), paths=[str(f)])
    porcelain.commit(str(repo_dir), message=message.encode(), author=who.encode(), committer=who.encode(),
                     author_timestamp=when, commit_timestamp=when, author_timezone=0, commit_timezone=0, sign=False)


@pytest.fixture
def repo(tmp_path):
    from dulwich import porcelain
    d = tmp_path / "shop"
    d.mkdir()
    porcelain.init(str(d))
    _commit(d, {"README.md": "# Shop\n", "app/cart.py": "def total(items):\n    return sum(items)\n"},
            "Start the shop", when=1_700_000_000)
    _commit(d, {"app/cart.py": "def total(items):\n    return sum(items) * 1.2\n"},
            "Fix the total: TAX was missing", who="Bob Builder <bob@example.com>", when=1_700_100_000)
    _commit(d, {"docs/guide.md": "How to use the shop\n"}, "Write the guide", when=1_700_200_000)
    _commit(d, {"docs/guide.md": None}, "Remove the guide again", when=1_700_300_000)
    return d


def test_not_a_repository_or_no_commits(tmp_path):
    from dulwich import porcelain
    from gdg.history import GitHistory, recent_note
    plain = tmp_path / "plain"
    plain.mkdir()
    assert GitHistory.open(plain) is None and recent_note(plain) is None
    empty = tmp_path / "empty"
    empty.mkdir()
    porcelain.init(str(empty))
    assert GitHistory.open(empty) is None


def test_recent_commits_newest_first_without_emails(repo):
    from gdg.history import GitHistory, format_commits
    h = GitHistory.open(repo)
    commits = h.recent()
    assert [c["subject"] for c in commits] == ["Remove the guide again", "Write the guide", "Fix the total: TAX was missing",
                                               "Start the shop"]
    assert commits[2]["author"] == "Bob Builder" and commits[2]["files"] == ["app/cart.py"]
    assert commits[0]["files"] == ["docs/guide.md"]                        # a deletion names the file too
    assert commits[3]["date"].startswith("2023-11-14")
    text = format_commits(commits)
    assert "@" not in text and "example.com" not in text
    assert h.branch() in ("master", "main")
    h.close()


def test_one_files_history(repo):
    from gdg.history import GitHistory
    h = GitHistory.open(repo)
    assert [c["subject"] for c in h.for_file("app/cart.py")] == ["Fix the total: TAX was missing", "Start the shop"]
    assert [c["subject"] for c in h.for_file("docs/guide.md")] == ["Remove the guide again", "Write the guide"]
    assert h.for_file("no/such.py") == []
    h.close()


def test_words_in_messages(repo):
    from gdg.history import GitHistory
    h = GitHistory.open(repo)
    assert [c["subject"] for c in h.search("tax")] == ["Fix the total: TAX was missing"]
    assert h.search("nothing like this") == []
    h.close()


def test_what_one_commit_changed(repo):
    from gdg.history import GitHistory
    h = GitHistory.open(repo)
    sha = h.recent()[2]["sha"]
    c = h.commit(sha[:7])
    assert c["message"] == "Fix the total: TAX was missing" and c["files"] == ["app/cart.py"]
    assert "-    return sum(items)\n+    return sum(items) * 1.2" in c["diff"]
    assert h.commit("zzzz") is None and h.commit("12") is None and h.commit("deadbeef") is None
    h.close()


def test_a_long_change_is_cut(repo, monkeypatch):
    from gdg import history
    _commit(repo, {"big.txt": "".join(f"line {i}\n" for i in range(2000))}, "A big file")
    monkeypatch.setattr(history, "MAX_DIFF_LINES", 50)
    h = history.GitHistory.open(repo)
    diff = h.commit(h.recent()[0]["sha"])["diff"]
    assert diff.count("\n") == 50 and diff.rstrip().endswith("more lines)")
    h.close()


def test_a_project_inside_a_bigger_repository(repo):
    from gdg.history import GitHistory
    h = GitHistory.open(repo / "app")
    assert h.prefix == "app"
    assert [c["subject"] for c in h.recent()] == ["Fix the total: TAX was missing", "Start the shop"]
    assert h.recent()[0]["files"] == ["cart.py"]                          # paths from the project's folder
    assert [c["subject"] for c in h.for_file("cart.py")] == ["Fix the total: TAX was missing", "Start the shop"]
    first = h.commit(h.recent()[1]["sha"])
    assert "app/cart.py" in first["diff"] and "README.md" not in first["diff"]   # only the project's folder
    h.close()


def _learn(folder: Path):
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    p = learn(ProjectStore().add("folder", str(folder)))
    return p, open_index(p)


def test_learning_adds_the_newest_commits_and_runs_no_git(repo, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("DevGuide must not run git")
    monkeypatch.setattr(subprocess, "Popen", refuse)
    before = sorted((str(f), f.stat().st_mtime_ns) for f in (repo / ".git").rglob("*") if f.is_file())
    p, ix = _learn(repo)
    note = ix.read_text("@git/recent.md")
    assert note and "Fix the total: TAX was missing" in note and "git was not run" in note
    assert any(h.path == "@git/recent.md" for h in ix.search("TAX missing", 5))
    from gdg.guide import Guide
    assert "It is a git repository" in Guide(None, ix, "m", project=p).project_facts()
    ix.close()
    after = sorted((str(f), f.stat().st_mtime_ns) for f in (repo / ".git").rglob("*") if f.is_file())
    assert before == after                                                 # the repository is only read


def test_a_folder_without_git_gets_no_note(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    (d / "a.py").write_text("x = 1\n")
    p, ix = _learn(d)
    assert ix.read_text("@git/recent.md") is None
    from gdg.guide import Guide
    assert "git repository" not in Guide(None, ix, "m", project=p).project_facts()
    ix.close()


def test_the_git_history_tool(repo):
    from gdg.guide import TOOL_DEFS, GuideTools, describe_call
    assert "git_history" in {t["function"]["name"] for t in TOOL_DEFS}
    _p, ix = _learn(repo)
    t = GuideTools(ix)
    assert "the newest commits" in t.run("git_history", {})
    out = t.run("git_history", {"path": "app/cart.py"})
    assert out.startswith("Commits that changed app/cart.py") and "Bob Builder: Fix the total" in out
    assert "TAX was missing" in t.run("git_history", {"text": "tax"})
    sha = out.split("- ", 1)[1].split()[0]
    shown = t.run("git_history", {"commit": sha})
    assert shown.startswith(f"Commit {sha}") and "+    return sum(items) * 1.2" in shown
    assert "outside the project" in t.run("git_history", {"path": "../../etc/passwd"})
    assert describe_call("git_history", {"path": "app/cart.py"}) == "Reading the history of app/cart.py"
    ix.close()


def test_the_tool_without_a_repository(tmp_path):
    from gdg.guide import GuideTools
    d = tmp_path / "plain"
    d.mkdir()
    (d / "a.py").write_text("x = 1\n")
    _p, ix = _learn(d)
    assert "not a git repository" in GuideTools(ix).run("git_history", {})
    ix.close()


def test_packaging_has_dulwich():
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    spec = (ROOT / "packaging" / "gdg.spec").read_text(encoding="utf-8")
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "dulwich" in req and 'collect_submodules("dulwich")' in spec and "jelmer/dulwich" in notices
    assert "Apache-2.0" in notices.split("## dulwich")[1][:300]


def test_no_network_is_used(repo, monkeypatch):
    import socket
    from gdg.history import GitHistory

    def no_network(*a, **k):
        raise AssertionError("reading the history must not go online")
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    h = GitHistory.open(repo)
    assert h.recent() and h.for_file("app/cart.py") and h.commit(h.recent()[0]["sha"])
    h.close()
    assert os.path.isdir(repo / ".git")
