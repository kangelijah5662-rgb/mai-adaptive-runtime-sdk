"""Run with uv run --isolated --no-project --with-editable . python examples/quickstart.py from the checkout."""

from mai import Intelligence, TaskError

app = Intelligence(allow=["profit", "match"])
print(
    "Profit in cents:",
    app.execute("profit", price=2599, cost=1300, fees=199)["result"]["profit"],
)
for expected in ("742851", "999999"):
    try:
        out = app.execute("reference", text="Order 742851", expected=expected)
        print(expected, "accepted", out["result"]["reference"])
    except TaskError as exc:
        if str(exc) != "mismatch":
            raise
        print(expected, "stopped:", exc)
