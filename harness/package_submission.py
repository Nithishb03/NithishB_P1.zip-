"""Create a clean, single-root-folder submission zip without runner or VCS state."""
from __future__ import annotations

import argparse
from pathlib import Path
import zipfile

EXCLUDED_DIRS = {
    ".git", ".github", "__pycache__", ".pytest_cache", ".venv", "venv",
    "node_modules", "dist",
}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".zip"}
ROOT_FILES = {
    "DESIGN.md", "README.md", "docker-compose.yml", "Dockerfile",
    "requirements.txt", ".gitignore",
}
ROOT_DIRS = {"nginx", "migrations", "app", "tests", "harness", "frontend"}
REQUIRED = {
    "DESIGN.md", "README.md", "docker-compose.yml", "Dockerfile",
    "requirements.txt", ".gitignore", "nginx/", "migrations/",
    "app/", "tests/", "harness/", "frontend/",
    "frontend/package.json", "frontend/package-lock.json",
}


def included(path: Path) -> bool:
    if any(part in EXCLUDED_DIRS for part in path.parts):
        return False
    if path.suffix in EXCLUDED_SUFFIXES or path.name.endswith(".zip"):
        return False
    return True


def package(root: Path, folder_name: str, output: Path) -> None:
    missing = [name for name in ROOT_FILES if not (root / name).is_file()]
    missing += [name for name in ROOT_DIRS if not (root / name).is_dir()]
    missing += [name for name in REQUIRED if "/" in name and not (root / name).exists()]
    if missing:
        raise FileNotFoundError(f"Required project deliverables missing: {missing}")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name in sorted(ROOT_FILES):
            path = root / name
            archive.write(path, f"{folder_name}/{name}")
        for dirname in sorted(ROOT_DIRS):
            base = root / dirname
            for path in sorted(base.rglob("*")):
                if path.is_file() and included(path.relative_to(root)):
                    archive.write(path, f"{folder_name}/{path.relative_to(root).as_posix()}")
    with zipfile.ZipFile(output) as archive:
        names = set(archive.namelist())
        files = {name for name in names if not name.endswith("/")}
        roots = {name.split("/", 1)[0] for name in names}
        missing = [name for name in REQUIRED if
                   (f"{folder_name}/{name}" not in names and
                    not any(x.startswith(f"{folder_name}/{name}") for x in names))]
        if missing:
            raise RuntimeError(f"Archive is missing mandatory deliverables: {missing}")
        if roots != {folder_name}:
            raise RuntimeError(f"Archive must contain one top-level folder, found {roots}")
        forbidden = [name for name in names if any(part in EXCLUDED_DIRS for part in Path(name).parts)
                     or Path(name).suffix in EXCLUDED_SUFFIXES or name.endswith(".zip")]
        if forbidden:
            raise RuntimeError(f"Forbidden archive entries found: {forbidden[:10]}")
    print(f"Submission archive: {output}")
    print(f"Top-level folder: {folder_name}/")
    print(f"Files packaged: {len(files)}")
    print("Archive audit: PASS (single root; no .git/.github/cache/venv/node_modules/dist/pyc/zip entries)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder-name", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not args.folder_name or "/" in args.folder_name or "\\" in args.folder_name or args.folder_name in {".", ".."}:
        parser.error("--folder-name must be a single safe directory name")
    package(Path.cwd().resolve(), args.folder_name, args.output.resolve())


if __name__ == "__main__":
    main()
