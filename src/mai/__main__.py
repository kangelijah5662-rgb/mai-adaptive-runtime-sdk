import argparse
import json
from pathlib import Path

from . import Intelligence, TaskError


def main() -> None:
    parser = argparse.ArgumentParser(description="Local MAI tasks")
    parser.add_argument("intent")
    parser.add_argument("--helper", type=Path)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--memory-mib", type=int, default=512)
    for key in ("price", "cost", "fees"):
        parser.add_argument("--" + key, type=int)
    parser.add_argument("--expected")
    parser.add_argument("--text")
    args = vars(parser.parse_args())
    try:
        ai = Intelligence(
            language_helper=args.pop("helper"), memory_mib=args.pop("memory_mib")
        )
        if args["image"]:
            with args["image"].open("rb") as stream:
                args["image"] = stream.read(8_000_001)
        print(json.dumps(ai.execute(args.pop("intent"), **args), ensure_ascii=False))
    except (TaskError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
