"""Compatibility entry for the isolated Windows WebUI drill. Discovery only by default."""

import argparse
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--install", type=Path, required=True, help="Absolute DSH installation directory")
    parser.add_argument(
        "--channel", choices=["msedge"], default="msedge", help="Use a profile for other browsers"
    )
    parser.add_argument("--show-paths", action="store_true")
    parser.add_argument("--output")
    parser.add_argument("--approve")
    args = parser.parse_args()
    command = ["--host", "dsh", "--executable", str(args.install / "DeepSeek Harness.exe")]
    if args.show_paths:
        command.append("--show-paths")
    if args.output is not None:
        command.extend(["--output", args.output])
    if args.approve is not None:
        command.extend(["--approve", args.approve])
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from apcheck.hosts import main as hosts

    return hosts(command)


if __name__ == "__main__":
    raise SystemExit(main())
