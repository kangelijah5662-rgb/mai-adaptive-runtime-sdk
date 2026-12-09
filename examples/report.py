"""Read a user-selected local CSV. Print only the final report or a failure code."""

import sys
from pathlib import Path
from mai.sdk import profit_report

if __name__ == "__main__":
    path = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(__file__).with_name("products.csv")
    )
    with path.open("rb") as f:
        data = f.read(200001).decode("utf-8-sig")
    result = profit_report(data)
    if not result["ok"]:
        raise SystemExit(
            next(
                n["status"]
                for n in result["nodes"].values()
                if n["status"] not in ("ok", "blocked")
            )
        )
    print(result["values"]["report"])
