"""Collect prospective traces, recompute scores, or export a private blind review."""

import argparse
import gzip
import hashlib
import itertools
import json
import math
import random
import re
import secrets
import statistics
import subprocess
import sys
import time
from pathlib import Path

CASES = [
    (
        "en",
        "彩排改到 18:07，正式演出的时间不变。",
        [r"rehears", "unchanged|same|not chang|as planned|remain", "18:07"],
    ),
    (
        "zh",
        "The tide peaks at 05:46, well before sunrise.",
        ["潮", "日出", "前", "05:46"],
    ),
    (
        "en",
        "天文馆从 09:08 到 10:17 暂停入场。",
        ["planetarium", "admission|entry|enter|closed|entrance", "09:08", "10:17"],
    ),
    (
        "zh",
        "At 13:48 the clock stopped, but the bell kept ringing.",
        ["钟", "停", "响", "13:48"],
    ),
    (
        "en",
        "直播原定 21:24 开始，现推迟到 22:03。",
        [
            "live|stream|broadcast",
            "delay|postpon|pushed|reschedul|moved",
            "21:24",
            "22:03",
        ],
    ),
    (
        "zh",
        "Please tune in at 06:29 for the coastal weather bulletin.",
        ["海岸|沿海|海滨|海边", "天气|气象", "06:29"],
    ),
    (
        "en",
        "暴雨警报在 23:43 解除。",
        ["rain|storm", "lift|cancel|end|clear|withdraw", "23:43"],
    ),
    (
        "zh",
        "The orchestra takes a break at 19:13 and resumes at 19:32.",
        ["乐", "休", "继续|恢复|重新|再", "19:13", "19:32"],
    ),
    (
        "en",
        "冰雕展厅的温度从零下 14 度升到了零下 8 度。",
        [
            "ice",
            "sculpt|carv",
            "rose|risen|rise|increas|warm|went up|climb",
            "minus|negative|below zero|[-−]14",
        ],
    ),
    (
        "zh",
        "The survey marker is 24 meters below sea level.",
        ["海平面", "低|下", "米"],
    ),
    (
        "en",
        "积分可以是负数，但不能低于 -50。",
        [
            "point|score|credit",
            "negative",
            "cannot|can't|must not|may not|no lower|not be|never|at least",
            "[-−]50|minus 50|negative 50",
        ],
    ),
    (
        "zh",
        "A minus 3 adjustment applies only to the final score.",
        ["扣|减|负|[-−]3", "最终|最后|总分", "仅|只"],
    ),
    (
        "en",
        "山谷清晨只有零下 21 度，河面已经结冰。",
        ["valley", "river", "ice|froz", "minus|negative|below zero|[-−]21"],
    ),
    (
        "zh",
        "At minus 9 degrees the ink stopped flowing.",
        ["零下|负|[-−]9", "墨", "停止|不再|无法|不流|凝|流不"],
    ),
    (
        "en",
        "请把第 007 页夹在附录之前，保留原来的页码。",
        ["007", "appendix|appendices", "before|ahead|front", "page"],
    ),
    (
        "zh",
        "The composer wrote 12 variations, of which 5 remain unpublished.",
        ["作曲", "变奏", "未|没有|尚无"],
    ),
    (
        "en",
        "每张海报宽 42.5 厘米，高 63 厘米，边框另计。",
        ["poster", "wide|width|by|×", "high|height|tall|by|×", "frame|border"],
    ),
    (
        "zh",
        "The mural uses 1.75 liters of blue paint per square meter.",
        ["壁画|墙画", "蓝", "平方", "升"],
    ),
    (
        "en",
        "棋手在第 38 步认输，比赛没有进入加时。",
        [
            "resign|conced|admit|surrender|gave up",
            "move",
            "not|no |without|never|didn't",
        ],
    ),
    (
        "zh",
        "Split the 84 seedlings equally between the two shaded plots.",
        ["苗", "均|平分", "阴|荫|遮"],
    ),
    (
        "en",
        "手稿编号 003581 只允许现场查阅，不能外借。",
        ["003581", "manuscript", "only|solely", "not|cannot|can't|no |prohibit|never"],
    ),
    (
        "zh",
        "A roll of film has 36 exposures, but 2 frames are blank.",
        ["胶卷|胶片", "空白|空的|白片|空帧|空拍"],
    ),
    (
        "en",
        "换乘通道比地面路线短 120 米，却没有电梯。",
        ["short", "elevator|lift", "no |without|lack|not|doesn't"],
    ),
    (
        "zh",
        "The pottery class costs 95 yuan, including clay but excluding firing.",
        ["陶", "泥|土", "烧", "不含|不包|另|除外|不计|不在"],
    ),
    (
        "en",
        "除非得到作者许可，否则不要转载这首诗。",
        [
            "poem|poetry",
            "permission|consent|authori|approv",
            "unless|without|not|don't",
        ],
    ),
    (
        "zh",
        "Neither recording captures the sound of the distant waterfall.",
        ["录", "瀑布", "没有|未|都没|都不|均不|无法|听不到"],
    ),
    (
        "en",
        "导演建议保留片尾的沉默，删掉旁白。",
        ["director", "silence|silent", "narrat|voice", "remov|cut|delet|omit|drop"],
    ),
    (
        "zh",
        "The matinee is sold out, although seats remain for the evening show.",
        ["午|日场|白天|早场", "售罄|售完|卖完|满", "晚"],
    ),
    (
        "en",
        "只有退潮时，游客才能步行到达灯塔。",
        ["lighthouse", "tide", "walk|foot", "only"],
    ),
    (
        "zh",
        "Please fold the map along the dotted line without tearing it.",
        ["地图", "虚线|点线", "折", "撕|破"],
    ),
    (
        "en",
        "尽管封面已经褪色，书脊上的金字仍清晰可见。",
        ["cover", "spine", "gold", "visible|clear|legible|read"],
    ),
    (
        "zh",
        "The panel postponed the vote rather than rejecting the proposal.",
        ["投票|表决", "推迟|延|暂缓", "拒|否决|驳回", "不|未|没"],
    ),
]


DUAL = "realtime_dual_retry"
ARMS = ["adaptive", "predict_retry", "realtime_retry", "qwen", "meadow", DUAL]
FINGERPRINT = hashlib.sha256(json.dumps(CASES, ensure_ascii=False).encode()).hexdigest()


def schedule():
    rng = random.Random(7309)
    for block in range(2):
        order = rng.sample(range(len(CASES)), len(CASES))
        for arm in rng.sample(ARMS, len(ARMS)):
            for i in order:
                yield block, arm, i


def answer(i, v):
    return (v.get("values") or {}).get(
        "english" if CASES[i][0] == "en" else "chinese"
    ) or ""


def grade(i, v):
    return bool(
        v.get("ok")
        and all(re.search(pattern, answer(i, v), re.I) for pattern in CASES[i][2])
    )


def collect(bundle, path):
    if not bundle.is_file():
        raise SystemExit("Supply a trusted compiled language helper")
    from mai.studio import Q, M
    from mai.daemon import dedicated

    with dedicated() as server:
        installed = {(m["name"], m["digest"]) for m in server.call("tags")["models"]}
        if not {(m.name, m.digest) for m in (Q, M)} <= installed:
            raise SystemExit("Both pinned local models are required")
    cmd = [sys.executable, "-m", "mai.desktop", "--helper", str(bundle.resolve())]
    with path.open("x", encoding="utf8") as f:
        for (block, arm), group in itertools.groupby(schedule(), lambda x: x[:2]):
            with subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf8",
            ) as p:
                for _, _, i in group:
                    lang, text, _ = CASES[i]
                    req = dict(
                        goal="翻译成英文" if lang == "en" else "翻译成中文",
                        text=text,
                        models=True,
                        translation_policy=arm,
                        reuse_translation=False,
                    )
                    line = json.dumps(req) + "\n"
                    start = time.monotonic()
                    p.stdin.write(line)
                    p.stdin.flush()
                    while True:
                        v = json.loads(p.stdout.readline())
                        if v["event"] in ("result", "fatal"):
                            break
                    ms = 1000 * (time.monotonic() - start)
                    row = dict(
                        fingerprint=FINGERPRINT,
                        block=block,
                        arm=arm,
                        case=i,
                        ms=ms,
                        passed=grade(i, v),
                        response=v,
                    )
                    f.write(
                        json.dumps(row, ensure_ascii=False, separators=(",", ":"))
                        + "\n"
                    )
                    f.flush()
                    if v["event"] == "fatal":
                        raise RuntimeError(
                            "fatal bridge failure, retain incomplete trace"
                        )
                p.stdin.close()
                if p.wait(timeout=45):
                    raise RuntimeError("worker exit")
            print(block, arm, flush=True, file=sys.stderr)


def read(path):
    op = gzip.open if path.suffix == ".gz" else open
    with op(path, "rt", encoding="utf8") as f:
        rows = list(map(json.loads, f))
    if [(r["block"], r["arm"], r["case"]) for r in rows] != list(schedule()):
        raise ValueError("missing, extra or reordered records")
    for r in rows:
        v = r["response"]
        if (
            r["fingerprint"] != FINGERPRINT
            or r["passed"] is not grade(r["case"], v)
            or v["event"] != "result"
            or v["energy_j"] is not None
            or not 0 < r["ms"] < math.inf
            or any(t.get("cache_hit") for t in v.get("routes", []))
            or v.get("translation_policy", r["arm"]) != r["arm"]
        ):
            raise ValueError("invalid record")
        if min(v["peak_rss"], v["peak_system_swap"]) < 0:
            raise ValueError("negative memory")
    return rows


def calls(r):
    return sum(e["action"] == "infer" for e in r["response"]["audit"])


def report(rows):
    print("# Prospective translation study\n")
    print(
        "32 distinct prompts, repeated twice per policy. First counts passing requests with exactly one inference. Times include failures. Energy unavailable.\n"
    )
    arms = {arm: [r for r in rows if r["arm"] == arm] for arm in ARMS}
    for title, group in [
        ("Single-slot comparison", ARMS[:-1]),
        ("Larger model reservation, separate resource envelope", [DUAL]),
    ]:
        print(f"## {title}\n")
        print(
            "|Policy|Pass / 64|First / 64|Seconds|Median ms|p95 ms|Calls|Loads|Peak RSS MiB|System swap MiB|"
        )
        print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for arm in group:
            a = arms[arm]
            times = sorted(r["ms"] for r in a)
            fields = [
                arm,
                sum(r["passed"] for r in a),
                sum(r["passed"] and calls(r) == 1 for r in a),
                round(sum(times) / 1000, 3),
                round(statistics.median(times)),
                round(times[math.ceil(0.95 * len(times)) - 1]),
                sum(map(calls, a)),
                sum(e["action"] == "load" for r in a for e in r["response"]["audit"]),
            ]
            fields.extend(
                round(max(r["response"][k] for r in a) / 2**20, 1)
                for k in ("peak_rss", "peak_system_swap")
            )
            print("|" + "|".join(map(str, fields)) + "|")
        print()
    print("## Paired differences\n")
    for old, new in [
        (x, "realtime_retry") for x in ARMS[:-1] if x != "realtime_retry"
    ] + [("realtime_retry", DUAL)]:
        pairs = list(zip(arms[old], arms[new]))
        gains = [a["case"] for a, b in pairs if not a["passed"] and b["passed"]]
        losses = [a["case"] for a, b in pairs if a["passed"] and not b["passed"]]
        delta = sum(b["ms"] - a["ms"] for a, b in pairs) / 1000
        print(
            f"- {old} → {new} gained {len(gains)} and lost {len(losses)}, time change {delta:+.3f} s. Lost case IDs (zero-based, repeated per loss) {sorted(losses)}."
        )


def blind(rows, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    groups = {}
    for r in rows:
        i = r["case"]
        groups.setdefault((i, answer(i, r["response"])), []).append(
            [r["block"], r["arm"], i]
        )
    items = list(groups.items())
    secrets.SystemRandom().shuffle(items)
    with (
        (directory / "review.jsonl").open("x", encoding="utf8") as public,
        (directory / "key.jsonl").open("x", encoding="utf8") as key,
    ):
        for (i, text), refs in items:
            token = secrets.token_hex(12)
            row = dict(
                id=token,
                source=CASES[i][1],
                target=CASES[i][0],
                translation=text,
                acceptable=None,
                notes="",
            )
            print(json.dumps(row, ensure_ascii=False), file=public)
            print(json.dumps(dict(id=token, records=refs)), file=key)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("path", type=Path)
    p.add_argument(
        "--helper",
        type=Path,
        dest="bundle",
        help="Run all arms including optional dual residency (3584 MiB model reservation). Supply a trusted compiled macOS language helper.",
    )
    p.add_argument("--blind", type=Path)
    a = p.parse_args()
    if a.bundle:
        if a.path.suffix == ".gz":
            p.error("collect into a fresh .jsonl file, then gzip")
        collect(a.bundle, a.path)
    records = read(a.path)
    if a.blind:
        blind(records, a.blind)
    report(records)
