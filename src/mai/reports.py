"""Two-period product contribution statements. All arithmetic uses integer cents."""

import csv
import io
import re
from .engine import TaskError
from .planner import Skill

HEADERS = ("period,sku,revenue,cost,fees", "期间,商品,收入,成本,费用")


def money(n):
    return f"{'-' if n < 0 else ''}{abs(n) // 100}.{abs(n) % 100:02d}"


def cents(s):
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", s):
        raise TaskError("report_amount")
    whole, _, part = s.partition(".")
    return int(whole) * 100 + int(part.ljust(2, "0"))


def parse(text):
    if not isinstance(text, str) or len(text) > 50000:
        raise TaskError("report_size")
    rows = {}
    try:
        reader = csv.reader(
            io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True
        )
        header = [x.strip().lower() for x in next(reader, [])]
        if header not in [h.split(",") for h in HEADERS]:
            raise TaskError("report_header")
        for row in reader:
            if not row:
                continue
            if len(row) != 5:
                raise TaskError("report_header")
            month, sku, *amounts = [s.strip() for s in row]
            if not re.fullmatch(r"[1-9][0-9]{3}-(0[1-9]|1[0-2])", month):
                raise TaskError("report_period")
            if (
                not sku
                or len(sku) > 64
                or not sku.isprintable()
                or sku.startswith(("=", "+", "-", "@"))
            ):
                raise TaskError("report_sku")
            group = rows.setdefault(month, {})
            if sku in group:
                raise TaskError("report_duplicate")
            group[sku] = [cents(s) for s in amounts]
    except csv.Error as exc:
        raise TaskError("report_header") from exc
    if len(rows) != 2:
        raise TaskError("report_period")
    return rows


def compare(rows):
    before, after = sorted(rows)
    a, b = rows[before], rows[after]
    if a.keys() != b.keys():
        raise TaskError("report_unpaired")
    products = []
    for sku, x in a.items():
        y = b[sku]
        old = x[0] - x[1] - x[2]
        new = y[0] - y[1] - y[2]
        effects = [y[0] - x[0], x[1] - y[1], x[2] - y[2]]
        if sum(effects) != new - old:
            raise TaskError("report_reconcile")
        products.append(
            dict(sku=sku, before=old, after=new, delta=new - old, effects=effects)
        )
    products.sort(key=lambda p: (p["delta"], p["sku"]))
    return dict(
        months=[before, after],
        products=products,
        totals={k: sum(p[k] for p in products) for k in ("before", "after", "delta")},
    )


def render(data):
    t = data["totals"]
    declines = [p for p in data["products"] if p["delta"] < 0]
    lines = [
        "商品利润变动报告",
        " → ".join(data["months"]),
        f"共 {len(data['products'])} 件商品，其中 {len(declines)} 件利润下降。",
        f"合计利润 {money(t['before'])} → {money(t['after'])}，变动 {money(t['delta'])}。",
        "",
        "下降商品（按降幅金额排序）" if declines else "没有利润下降的商品。",
    ]
    for p in declines:
        lines.append(
            f"{p['sku']}    {money(p['before'])} → {money(p['after'])}    变动 {money(p['delta'])}"
        )
        lines.append(
            "对利润的影响    "
            + "    ".join(
                k + " " + money(v)
                for k, v in zip(("收入", "成本", "费用"), p["effects"])
            )
        )
    lines.extend(
        [
            "",
            "口径为收入减成本及费用，假设所有金额使用同一币种。分项反映账面变化，无法单凭此表判断销量、定价等业务原因。",
        ]
    )
    return "\n".join(lines)


REPORT_SKILLS = (
    Skill("retail.read_csv", "ledger", ("raw",), lambda d, t: parse(d["raw"]), 8),
    Skill(
        "retail.compare",
        "comparison",
        ("ledger",),
        lambda d, t: compare(d["ledger"]),
        8,
    ),
    Skill(
        "retail.report_zh",
        "report",
        ("comparison",),
        lambda d, t: render(d["comparison"]),
        4,
    ),
)
