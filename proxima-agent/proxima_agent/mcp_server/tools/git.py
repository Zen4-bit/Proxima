"""Git tools: status, diff, history, blame, commit, branch and stash."""
from typing import Annotated, Literal, Optional

from pydantic import Field

from ...tools.coding import git_ops
from ._common import fail, resolve_path, short

_REPO = Annotated[str, Field(description="Repository folder. Defaults to the working folder.")]


def _not_option(value: str, what: str) -> str:
    """Rejects values starting with '-' so git never reads them as options (e.g. --output=<file>)."""
    value = str(value or "").strip()
    if value.startswith("-"):
        fail(f"'{value}' is not a valid {what}.")
    return value


def _git(args: list, cwd: str, empty: str = "") -> str:
    """Runs git; a failed command raises a tool error with git's message."""
    ok, out = git_ops.run_git(args, cwd)
    if not ok:
        fail(out)
    return out or empty


def register(kit) -> None:
    @kit.tool("git", title="Git status", read_only=True, summary=lambda p: "Git status")
    def git_status(repo: _REPO = ".") -> str:
        """Current branch, upstream state and changed files."""
        return _git(["status", "--short", "--branch"], resolve_path(repo), "Clean working tree.")

    @kit.tool("git", title="Git diff", read_only=True,
              summary=lambda p: f"Git diff {p.get('path') or ''}".strip())
    def git_diff(
        repo: _REPO = ".",
        path: Annotated[Optional[str], Field(description="Limit the diff to this file or folder.")] = None,
        staged: Annotated[bool, Field(description="Show staged changes instead of unstaged ones.")] = False,
        summary_only: Annotated[bool, Field(description="Only list changed files with line counts.")] = False,
    ) -> str:
        """Show uncommitted changes."""
        args = ["diff"] + (["--stat"] if summary_only else []) + (["--staged"] if staged else [])
        if path:
            args += ["--", path]
        return _git(args, resolve_path(repo), "No changes.")

    @kit.tool("git", title="Git log", read_only=True, summary=lambda p: "Git history")
    def git_log(
        repo: _REPO = ".",
        count: int = 15,
        path: Annotated[Optional[str], Field(description="Only commits that touched this path.")] = None,
    ) -> str:
        """Recent commits with author and age."""
        args = ["log", "-n", str(max(1, min(count, 200))), "--pretty=format:%h %ad %an  %s", "--date=short"]
        if path:
            args += ["--", path]
        return _git(args, resolve_path(repo), "No commits.")

    @kit.tool("git", title="Git show commit", read_only=True, summary=lambda p: f"Show commit {p['commit']}")
    def git_show(commit: str, repo: _REPO = ".", summary_only: bool = False) -> str:
        """Show one commit's message and changes."""
        commit = _not_option(commit, "commit")
        args = ["show", "--stat", commit] if summary_only else ["show", commit]
        return _git(args, resolve_path(repo))

    @kit.tool("git", title="Git blame", read_only=True, summary=lambda p: f"Blame {p['path']}")
    def git_blame(path: str, repo: _REPO = ".", start_line: Optional[int] = None,
                  end_line: Optional[int] = None) -> str:
        """Who last changed each line of a file."""
        args = ["blame"]
        if start_line and end_line:
            args += ["-L", f"{int(start_line)},{int(end_line)}"]
        return _git(args + ["--", path], resolve_path(repo))

    @kit.tool("git", title="Git commit", summary=lambda p: f"Commit: {short(p['message'], 60)}")
    def git_commit(
        message: str,
        repo: _REPO = ".",
        files: Annotated[Optional[list[str]], Field(description="Only stage these files. Empty = stage all changes.")] = None,
    ) -> str:
        """Stage changes and create a commit."""
        cwd = resolve_path(repo)
        _git(["add", "--", *files] if files else ["add", "-A"], cwd)
        return _git(["commit", "-m", message], cwd)

    @kit.tool("git", title="Git branches", summary=lambda p: f"Branch {p.get('action', 'list')} {p.get('name') or ''}".strip())
    def git_branch(
        action: Literal["list", "create", "switch"] = "list",
        name: Optional[str] = None,
        repo: _REPO = ".",
    ) -> str:
        """List branches, create a new branch (and switch to it), or switch to an
        existing branch."""
        cwd = resolve_path(repo)
        if action == "list":
            return _git(["branch", "-a", "-vv"], cwd, "No branches yet.")
        if not name:
            fail("Give a branch name.")
        name = _not_option(name, "branch name")
        if action == "create":
            return _git(["switch", "-c", name], cwd, f"Switched to a new branch '{name}'")
        return _git(["switch", name], cwd, f"Switched to branch '{name}'")

    @kit.tool("git", title="Git stash", summary=lambda p: f"Stash {p.get('action', 'save')}")
    def git_stash(action: Literal["save", "pop", "list"] = "save", repo: _REPO = ".") -> str:
        """Put uncommitted changes aside (save), bring them back (pop), or list stashes."""
        cwd = resolve_path(repo)
        if action == "list":
            return _git(["stash", "list"], cwd, "No stashes.")
        return _git(["stash", "pop"] if action == "pop" else ["stash"], cwd, "Done.")
