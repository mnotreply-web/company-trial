"""python3 -m wordcount [FILE]: print `lines words chars` for FILE, or stdin if FILE is `-` or missing."""
import argparse
import sys

from wordcount import count


def main(argv=None):
    parser = argparse.ArgumentParser(prog="wordcount", description=__doc__)
    parser.add_argument("file", nargs="?", default="-", help="file to count, `-` or missing for stdin")
    args = parser.parse_args(argv)
    if args.file == "-":
        text = sys.stdin.read()
    else:
        try:
            with open(args.file, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError as e:
            print(f"wordcount: {args.file}: {e.strerror}", file=sys.stderr)
            return 1
    print(*count(text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
