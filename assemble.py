"""Build a private source checkout from the SoloX v2.9.3 GitHub tarball.

SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "runtime"
PREFIX = "SoloX-2.9.3/"
SKIP = ("solox/public/adb/", "solox/public/scrcpy/")
BASE = "c7dc380bbbb39d3853e8ac3b0f1988c83ea2b20bde05bd41aae3f19cbf5d6b0d"
PATCHED = "3741c20818f6f9da943eed98707087c72745b7e79f74f98463c7e6b3d71c7487"


def digest(files):
    """Bind paths and file contents; ignore tar/gzip timestamps and compression."""
    result = sha256()
    for name, data in sorted(files.items()):
        result.update(name.encode("utf-8") + b"\0" + sha256(data).digest())
    return result.hexdigest()


def baseline(archive):
    # No extractall: write only the known, verified set of regular runtime files.
    files = {}
    with tarfile.open(archive, "r:gz") as source:
        for entry in source:
            if entry.isdir() or not entry.name.startswith(PREFIX + "solox/"):
                continue
            name = entry.name[len(PREFIX):]
            if name.startswith(SKIP):
                continue
            if not entry.isfile() or name in files or entry.size > 5_000_000 or len(files) >= 79:
                raise ValueError("Unexpected archive entry; use the original v2.9.3 tarball.")
            files[name] = source.extractfile(entry).read()
    if digest(files) != BASE:
        raise ValueError("Baseline mismatch: use the GitHub source tar.gz for SoloX v2.9.3.")
    return files


def assemble(archive):
    if TARGET.exists() or TARGET.is_symlink():
        raise ValueError("runtime already exists. Move it aside, including any reports, before rebuilding.")
    if not shutil.which("git"):
        raise ValueError("Git is required on PATH to apply the integration patch.")
    files = baseline(archive)
    with tempfile.TemporaryDirectory(prefix=".assemble-", dir=ROOT) as directory:
        stage = Path(directory)
        for name, data in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        # Do not discover a parent checkout or use its index. The report template
        # uses zero-context hunks; both input and output are content-pinned.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CEILING_DIRECTORIES"] = str(ROOT)
        subprocess.run(
            ["git", "-c", "core.autocrlf=false", "apply", "--unidiff-zero",
             "--whitespace=nowarn", str(ROOT / "patches/integration.patch")],
            cwd=stage, env=env, check=True,
        )
        patched = {p.relative_to(stage).as_posix(): p.read_bytes()
                   for p in stage.rglob("*") if p.is_file()}
        if digest(patched) != PATCHED:
            raise ValueError("Unexpected patch result. Check the patch and Git line endings.")

        for path in (ROOT / "overlay").rglob("*"):
            if path.is_file() and path.suffix in {".py", ".js"} and "__pycache__" not in path.parts:
                dest = stage / path.relative_to(ROOT / "overlay")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            shutil.copyfile(ROOT / name, stage / name)
        shutil.copytree(ROOT / "LICENSES", stage / "LICENSES")
        stage.rename(TARGET)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="SoloX-2.9.3.tar.gz (GitHub source archive)")
    try:
        assemble(parser.parse_args().archive)
    except (OSError, ValueError, tarfile.TarError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Assembly failed: {error}\n")
    print("Assembled runtime/ for local use. Run python run.py after installing dependencies.")
