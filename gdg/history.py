"""A project's git history, read from its .git folder with dulwich (pure Python, Apache-2.0): recent commits, the
commits that changed one file, commits whose message mentions something, and what one commit changed. Git is never
run, nothing goes over the network, and nothing in the repository is changed. Authors are shown by name (their email
addresses are left out).

Used for the guide's ``git_history`` tool and the ``@git/recent.md`` note made when the project is learnt.
"""
from __future__ import annotations

import io
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("gdg.history")

MAX_SCAN = 3000                  # commits looked through for one file or one word (newest first)
MAX_FILES_SHOWN = 30
MAX_DIFF_LINES = 400
RECENT_NOTE = 40


def _t(b) -> str:
    return b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b or "")


def _who(author: bytes) -> str:
    s = _t(author)
    return s.split("<", 1)[0].strip() or "?"


def _when(c) -> str:
    try:
        tz = timezone(timedelta(seconds=c.author_timezone))
        return datetime.fromtimestamp(c.author_time, tz).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return "?"


class GitHistory:
    def __init__(self, repo, prefix: str):
        self.repo = repo
        self.prefix = prefix.strip("/")                 # the project folder inside the repository ("" = the root)

    @classmethod
    def open(cls, folder: Path) -> GitHistory | None:
        """The history of the repository holding this folder, or None (no .git, dulwich missing, unreadable)."""
        try:
            from dulwich.repo import Repo
        except ImportError:
            return None
        folder = Path(folder).resolve()
        try:
            repo = Repo.discover(str(folder))
        except Exception:                                # noqa: BLE001 - not a repository
            return None
        try:
            root = Path(repo.path).resolve()
            prefix = folder.relative_to(root).as_posix() if folder != root else ""
            repo.head()                                  # a repository without commits has no history
        except Exception:                                # noqa: BLE001
            repo.close()
            return None
        return cls(repo, "" if prefix == "." else prefix)

    def close(self) -> None:
        try:
            self.repo.close()
        except Exception:                                # noqa: BLE001
            pass

    # -- paths -------------------------------------------------------------------------------------------------------
    def _repo_path(self, rel: str) -> str:
        rel = rel.strip("/").replace("\\", "/")
        return f"{self.prefix}/{rel}" if self.prefix else rel

    def _project_path(self, path: str) -> str:
        if self.prefix and path.startswith(self.prefix + "/"):
            return path[len(self.prefix) + 1:]
        return path if not self.prefix else ""

    def branch(self) -> str:
        try:
            ref = self.repo.refs.get_symrefs().get(b"HEAD", b"")
            return _t(ref).removeprefix("refs/heads/") or "(detached)"
        except Exception:                                # noqa: BLE001
            return ""

    # -- commits -----------------------------------------------------------------------------------------------------
    def _walk(self, limit: int):
        try:
            walker = self.repo.get_walker(max_entries=limit)
        except Exception:                                # noqa: BLE001
            return
        yield from walker

    def _changed(self, entry) -> list[str]:
        out: list[str] = []
        try:
            changes = entry.changes()
        except Exception:                                # noqa: BLE001
            return out
        for ch in changes:
            for c in (ch if isinstance(ch, list) else [ch]):          # a merge gives one list per parent
                for side in (c.new, c.old):
                    p = _t(side.path) if side is not None and side.path else ""
                    if p and p not in out:
                        out.append(p)
                        break
        return out

    def _summary(self, c, files: list[str] | None = None) -> dict:
        msg = _t(c.message).strip()
        return {"sha": _t(c.id)[:10], "date": _when(c), "author": _who(c.author), "subject": msg.split("\n", 1)[0][:200],
                "files": files or []}

    def recent(self, limit: int = 20) -> list[dict]:
        """The newest commits that touch the project's folder, with the files they changed."""
        out = []
        for entry in self._walk(MAX_SCAN):
            files = [self._project_path(p) for p in self._changed(entry)]
            files = [f for f in files if f]
            if self.prefix and not files:
                continue
            out.append(self._summary(entry.commit, files))
            if len(out) >= limit:
                break
        return out

    def for_file(self, rel: str, limit: int = 15) -> list[dict]:
        """The commits that changed this file (a project path), newest first."""
        from dulwich.object_store import tree_lookup_path
        path = self._repo_path(rel).encode("utf-8")
        store = self.repo.object_store

        def blob_at(tree_id):
            try:
                return tree_lookup_path(store.__getitem__, tree_id, path)[1]
            except (KeyError, NotADirectoryError, Exception):          # noqa: BLE001 - not there in that commit
                return None
        out = []
        for entry in self._walk(MAX_SCAN):
            c = entry.commit
            now = blob_at(c.tree)
            before = [blob_at(store[p].tree) for p in c.parents[:1]] if c.parents else [None]
            if now != before[0] and (now is not None or before[0] is not None):
                out.append(self._summary(c, [rel]))
                if len(out) >= limit:
                    break
        return out

    def search(self, text: str, limit: int = 15) -> list[dict]:
        """Commits whose message mentions ``text`` (any case)."""
        want = text.lower()
        out = []
        for entry in self._walk(MAX_SCAN):
            c = entry.commit
            if want in _t(c.message).lower():
                out.append(self._summary(c, [f for f in (self._project_path(p) for p in self._changed(entry)) if f]))
                if len(out) >= limit:
                    break
        return out

    def commit(self, sha: str) -> dict | None:
        """One commit: its whole message, the files it changed and the changes (the first MAX_DIFF_LINES lines)."""
        sha = sha.strip().lower()
        if len(sha) < 4 or not all(ch in "0123456789abcdef" for ch in sha):
            return None
        for entry in self._walk(MAX_SCAN):
            c = entry.commit
            if _t(c.id).startswith(sha):
                info = self._summary(c, [self._project_path(p) or p for p in self._changed(entry)])
                info["message"] = _t(c.message).strip()
                info["diff"] = self._diff(c)
                return info
        return None

    def _diff(self, c) -> str:
        from dulwich.patch import write_tree_diff
        buf = io.BytesIO()
        try:
            old = self.repo.object_store[c.parents[0]].tree if c.parents else None
            write_tree_diff(buf, self.repo.object_store, old, c.tree)
        except Exception as e:                           # noqa: BLE001
            return f"(the changes could not be shown: {e})"
        lines = _t(buf.getvalue()).split("\n")
        if self.prefix:                                   # only the project's folder
            keep, on = [], False
            for ln in lines:
                if ln.startswith("diff --git"):
                    on = f" a/{self.prefix}/" in ln or f" b/{self.prefix}/" in ln
                if on:
                    keep.append(ln)
            lines = keep
        if len(lines) > MAX_DIFF_LINES:
            lines = lines[:MAX_DIFF_LINES] + [f"… ({len(lines) - MAX_DIFF_LINES} more lines)"]
        return "\n".join(lines)


def format_commits(commits: list[dict], with_files: bool = True) -> str:
    out = []
    for c in commits:
        line = f"- {c['sha']} {c['date']} {c['author']}: {c['subject']}"
        if with_files and c["files"]:
            fs = c["files"]
            line += "\n  files: " + ", ".join(fs[:MAX_FILES_SHOWN]) + (f", … ({len(fs)})" if len(fs) > MAX_FILES_SHOWN
                                                                         else "")
        out.append(line)
    return "\n".join(out)


def recent_note(folder: Path) -> str | None:
    """``@git/recent.md`` for the project map: the branch and the newest commits; None without git history."""
    h = GitHistory.open(folder)
    if h is None:
        return None
    try:
        commits = h.recent(RECENT_NOTE)
        if not commits:
            return None
        return ("# Git history: the newest commits\n\nRead from the project's .git folder (git was not run). Branch: "
                f"{h.branch() or '?'}. Ask with the git_history tool for one file's history, a word in the messages "
                "or what one commit changed.\n\n" + format_commits(commits))
    finally:
        h.close()
