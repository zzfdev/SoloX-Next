"""Start the local SoloX-Next web UI. SPDX-License-Identifier: GPL-3.0-or-later"""
import argparse
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=50003, type=int)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Choose a port between 1 and 65535.")
    runtime = Path(__file__).resolve().parent / "runtime"
    if not (runtime / "solox/public/ios27.py").is_file():
        parser.error("Run python assemble.py <upstream.tar.gz> first.")
    sys.path.insert(0, str(runtime))
    os.umask(0o077)
    os.chdir(runtime)
    from solox.web import start

    print(f"Android  http://127.0.0.1:{args.port}/?platform=Android&lan=en")
    print(f"iOS      http://127.0.0.1:{args.port}/?platform=iOS&lan=en")
    start("127.0.0.1", args.port)


if __name__ == "__main__":
    main()
