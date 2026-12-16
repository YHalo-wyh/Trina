"""编程协作的隔离工作树和集成候选。原工作树只用于读取基线。"""
from __future__ import annotations

import hashlib
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .team_board import RevisionConflict
from .team_plan import filename, overlap
from .tools.external import run_external
from .tools.registry import ToolContext


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TeamGit:
    def __init__(self, ctx: ToolContext, project: Path):
        self.ctx = ctx
        self.project = project.resolve()
        self.folder = ctx.workspace / ctx.state.run_id
        self.folder.mkdir(parents=True, exist_ok=True)
        self.tree = self.folder / "src"
        self.patch = self.folder / "change.patch"

    def _checked(self, path: Path, *, write: bool = False) -> Path:
        base = self.ctx.workspace
        if self.ctx.config.sandbox_session and path == self.project:
            base = self.project
        return Path(self.ctx.guard.check_workspace_path(
            str(path), base, self.ctx.config.runtime_root, for_write=write))

    def git(self, *args: str, repo: Path | None = None, write: bool = False) -> str:
        root = self._checked(repo or self.project, write=write)
        # 忽略外层 Git 调用继承的索引和工作树设置，所有路径均按字面处理。
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        binary = "git"
        if self.ctx.config.sandbox_session:
            from .sandbox import git_environment, host_program
            binary, env = host_program("git"), git_environment()
        result = run_external(
            [binary, "--literal-pathspecs", "--no-optional-locks", "-c", "color.ui=false",
             "-c", "core.quotepath=false", "-c", "core.hooksPath=" + str(self.folder / "no-hooks"),
             "-c", "commit.gpgSign=false", "-c", "user.name=Trina", "-c", "user.email=trina@localhost", *args],
            self.ctx, cwd=str(root), tool="team.git", env=env, stream_output=False,
            required_level="exploit" if write else "detect")
        if not result.ok:
            raise ValueError(result.error or result.stderr.strip() or result.stdout.strip() or f"git {args[0]} 执行失败")
        return result.stdout

    def baseline(self) -> str:
        if Path(self.git("rev-parse", "--show-toplevel").strip()).resolve() != self.project:
            raise ValueError("请从 Git 仓库根目录运行 team")
        if self.git("status", "--porcelain=v1", "-z", "--untracked-files=normal"):
            raise ValueError("当前仓库有未提交的改动，未创建协作工作树")
        return self.git("rev-parse", "--verify", "HEAD").strip()

    def files(self, commit: str) -> list[str]:
        return self.git("ls-tree", "-rz", "--name-only", commit).split("\0")[:-1]

    @contextmanager
    def checkout(self, commit: str) -> Iterator[Path]:
        self._checked(self.tree, write=True)
        self.git("worktree", "add", "--detach", str(self.tree), commit, write=True)
        try:
            yield self.tree
        finally:
            # 不强制删除脏工作树，保留中断或失败时未提交的文件。
            try:
                self.git("worktree", "remove", "--", str(self.tree), write=True)
            except (ValueError, RuntimeError) as exc:
                self.ctx.audit.append("team.worktree_retained", path=str(self.tree), reason=str(exc))

    def file(self, name: str, *, write: bool = False) -> Path:
        path = self.tree / filename(name)
        if self.ctx.config.sandbox_session:
            self.ctx.config.sandbox_session.file(name)
        if (not path.resolve().is_relative_to(self.tree) or path.resolve() != path
                or any(p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(self.tree))):
            raise ValueError("不能通过链接访问其他路径")
        return self._checked(path, write=write)

    def _commit(self, name: str) -> str:
        self.git("diff", "--cached", "--check", repo=self.tree)
        self.git("commit", "--no-gpg-sign", "-m", f"Trina team {name}", repo=self.tree, write=True)
        return self.git("rev-parse", "HEAD", repo=self.tree).strip()

    def submit(self, task: dict) -> dict:
        paths = [p for p in task["files"] if self.file(p).is_file()]
        if not paths:
            raise ValueError("写任务没有可提交的文件")
        self.git("add", "--", *paths, repo=self.tree, write=True)
        changed = self.git("diff", "--cached", "--no-renames", "--name-only", "-z", repo=self.tree)
        if not changed or not set(changed.rstrip("\0").split("\0")) <= set(task["files"]):
            raise ValueError("补丁为空或含未分配的文件")
        self._checked(self.patch, write=True)
        self.git("diff", "--cached", "--no-renames", "--binary", "--full-index", "--no-ext-diff",
                 "--no-textconv", "--output=" + str(self.patch), repo=self.tree, write=True)
        self._commit(task["id"])
        return {"patch": str(self.patch), "patch_sha256": _digest(self.patch)}

    def check_inputs(self, task: dict) -> None:
        if task["base"] != task["candidate_base"]:
            changed = self.git("diff", "--no-renames", "--name-only", "-z", task["base"], task["candidate_base"])
            if overlap(task["result"]["reads"] + task["files"], changed.rstrip("\0").split("\0")):
                raise RevisionConflict("集成版本修改了本任务读取或写入的文件，需基于新版本重试")

    def integrate(self, task: dict, check: list[str]) -> tuple[dict, str]:
        """将补丁应用到最新已验收提交，先固定候选，再在候选上运行用户的检查。"""
        result = task["result"]
        patch = self._checked(Path(result["patch"]))
        if (not patch.is_relative_to(self.ctx.workspace) or patch.name != "change.patch"
                or _digest(patch) != result["patch_sha256"]):
            raise RevisionConflict("补丁路径或摘要与送审版本不一致")
        self.git("apply", "--index", "--check", "--", str(patch), repo=self.tree)
        self.git("apply", "--index", "--", str(patch), repo=self.tree, write=True)
        commit = self._commit(task["id"])
        receipt = {"patch_sha256": result["patch_sha256"], "commit": commit, "check": check}
        if self.ctx.config.sandbox_session:
            receipt["sandbox"] = self.ctx.config.sandbox_session.engine
        test = run_external(check, self.ctx, tool="team.check", required_level="exploit",
                            cwd=str(self._checked(self.tree, write=True)), stream_output=False)
        output = "\n".join([test.error, test.stdout, test.stderr]).strip()
        receipt.update(exit_code=test.code, seconds=round(test.duration, 3), output=output[-3000:])
        if not test.ok:
            return receipt, ""
        if (self.git("rev-parse", "HEAD", repo=self.tree).strip() != commit
                or self.git("status", "--porcelain=v1", "-z", "--untracked-files=no", repo=self.tree)):
            raise ValueError("验收期间候选提交或跟踪文件发生变化")
        if _digest(patch) != result["patch_sha256"]:
            raise RevisionConflict("验收期间补丁发生变化")
        return receipt, patch.read_text(encoding="utf-8", errors="replace")

    def pin(self, task: dict, commit: str) -> str:
        """独立引用只负责保留候选；只有 SQLite 验收事务可以推进集成指针。"""
        ref = f"refs/trina/{self.ctx.workspace.name}/{task['owner']}"
        self.git("update-ref", ref, commit, "", write=True)
        return ref

    def export(self, base: str, head: str) -> Path:
        path = self._checked(self.ctx.workspace / f"{head}.patch", write=True)
        self.git("diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index",
                 "--output=" + str(path), base, head, write=True)
        return path
