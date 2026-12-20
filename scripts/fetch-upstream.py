#!/usr/bin/env python3
"""Fetch one module's upstream source using the staged lockfile.

Usage: fetch-upstream.py <module-name> <destination-directory>

The lockfile is read from $CRAFT_PROJECT_DIR/upstream/gnome-build-meta.lock.json
(or the UPSTREAM_LOCKFILE environment variable). Tarball entries are
downloaded and verified against tar_sha256; git-only entries are fetched at
the exact lockfile commit. Any patches listed in the module entry are applied
to the source tree in order.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def fail(message: str) -> None:
    print(f"fetch-upstream: {message}", file=sys.stderr)
    raise SystemExit(1)


def run(args: list[str], *, cwd: Path | None = None) -> None:
    print("+", " ".join(args), flush=True)
    subprocess.run(args, cwd=cwd, check=True)


def lockfile_path() -> Path:
    override = os.environ.get("UPSTREAM_LOCKFILE")
    if override:
        return Path(override)
    project_dir = os.environ.get("CRAFT_PROJECT_DIR", os.getcwd())
    return Path(project_dir) / "upstream" / "gnome-build-meta.lock.json"


def fetch_tarball(module: dict, dest: Path, lock_dir: Path) -> None:
    url = module["tar_url"]
    expected = module["tar_sha256"]
    if not expected:
        fail(f"{module['name']}: tar_url present without tar_sha256")
    with tempfile.TemporaryDirectory(
        prefix="fetch-upstream-", dir=str(dest.parent)
    ) as tmp:
        tmp_path = Path(tmp)
        tarball = tmp_path / "source.tar"
        run(
            [
                "curl",
                "--fail",
                "--location",
                "--silent",
                "--show-error",
                "--retry",
                "3",
                "--retry-delay",
                "2",
                "--output",
                str(tarball),
                url,
            ]
        )
        digest = hashlib.sha256(tarball.read_bytes()).hexdigest()
        if digest != expected:
            fail(
                f"{module['name']}: sha256 mismatch for {url}: "
                f"got {digest}, expected {expected}"
            )
        extract_root = tmp_path / "extract"
        extract_root.mkdir()
        with tarfile.open(tarball) as archive:
            if hasattr(tarfile, "data_filter"):
                archive.extractall(extract_root, filter="data")
            else:
                archive.extractall(extract_root)
        entries = list(extract_root.iterdir())
        source_root = (
            entries[0] if len(entries) == 1 and entries[0].is_dir() else extract_root
        )
        dest.mkdir(parents=True, exist_ok=True)
        for child in source_root.iterdir():
            shutil.move(str(child), str(dest / child.name))
    apply_lock_patches(module, dest, lock_dir)


def fetch_git(module: dict, dest: Path, lock_dir: Path) -> None:
    repo = module["repo_url"]
    commit = module["commit"]
    if not repo or not commit:
        fail(f"{module['name']}: neither tarball nor git repo/commit in lockfile")
    dest.mkdir(parents=True, exist_ok=True)
    run(["git", "init", "-q"], cwd=dest)
    run(["git", "remote", "add", "origin", repo], cwd=dest)
    refs = [commit]
    if module.get("tag"):
        refs.append(f"refs/tags/{module['tag']}")
    if module.get("ref") and module["ref"] not in refs:
        refs.append(module["ref"])
    last_error: subprocess.CalledProcessError | None = None
    for ref in refs:
        try:
            run(["git", "fetch", "--depth=1", "origin", ref], cwd=dest)
            run(["git", "checkout", "-q", "FETCH_HEAD"], cwd=dest)
            head = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=dest, text=True
            ).strip()
            if head != commit:
                fail(
                    f"{module['name']}: fetched {ref} as {head}, expected {commit}"
                )
            break
        except subprocess.CalledProcessError as exc:
            last_error = exc
    else:
        fail(f"{module['name']}: could not fetch {repo} at {commit}: {last_error}")
    apply_lock_patches(module, dest, lock_dir)
    shutil.rmtree(dest / ".git", ignore_errors=True)


def apply_lock_patches(module: dict, dest: Path, lock_dir: Path) -> None:
    for patch in module.get("patches") or []:
        patch_path = lock_dir / patch
        if not patch_path.is_file():
            fail(f"{module['name']}: lockfile patch not found: {patch_path}")
        run(["git", "apply", str(patch_path)], cwd=dest)


def main() -> None:
    if len(sys.argv) != 3:
        fail("usage: fetch-upstream.py <module-name> <destination-directory>")
    name, dest_arg = sys.argv[1], sys.argv[2]
    path = lockfile_path()
    if not path.is_file():
        fail(f"lockfile not found: {path}")
    data = json.loads(path.read_text())
    module = data.get("modules", {}).get(name)
    if not module:
        fail(f"module {name!r} not in {path}")
    dest = Path(dest_arg)
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    version = module.get("version") or module.get("tag") or module.get("ref") or "?"
    print(f"fetch-upstream: {name} {version}", flush=True)
    if module.get("tar_url") and module.get("tar_sha256"):
        fetch_tarball(module, dest, path.parent)
    else:
        fetch_git(module, dest, path.parent)
    if not any(dest.iterdir()):
        fail(f"{name}: fetched an empty source tree")


if __name__ == "__main__":
    main()
