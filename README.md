# MAI · Modular Adaptive Intelligence

[简体中文](README.zh-CN.md) · [Research](RESEARCH.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

MAI is a Python research runtime for local tasks. It can calculate a report with permitted tools, choose between installed translators, and group independent requests to avoid repeated model loads. You can inspect the decisions and failures.

Experimental SDK. See the [license scope](LICENSE-SCOPE.md) and [notices](NOTICE).

The core SDK supports Python 3.10+. Image processing and the full test suite require Python 3.11+ for Pillow 13.

**Measured on one Mac.** With one model slot and retry enabled, recovery-aware routing passed 53 of 64 checks in 42.89 seconds. The previous predictor passed 52 in 47.94 seconds. Fixed Qwen was faster at 28.30 seconds and passed 50. These are repeated lexical checks on 32 inputs. [Reproduce the comparison and inspect failures](RESEARCH.md).

## Try it without a model

From this directory, use Python 3.10 or newer in a virtual environment.

```sh
python -m pip install .
python examples/quickstart.py
python examples/report.py
```

The first example computes 1,100 cents and stops an order mismatch. The second reads [synthetic product totals](examples/products.csv) and writes a Chinese report to stdout. The sample profit falls from 7,250 to 6,320. No API key is needed. Installation can fetch Python dependencies.

## Embed a checked calculation

```python
from pathlib import Path
from mai.sdk import profit_report

csv_text = Path("examples/products.csv").read_text(encoding="utf-8-sig")
result = profit_report(csv_text)
if result["ok"]:
    print(result["values"]["comparison"]["totals"])  # integer cents
else:
    print({key: node["status"] for key, node in result["nodes"].items()})
```

Use UTF-8 CSV with columns `period,sku,revenue,cost,fees` or the sample's Chinese header. Supply exactly two YYYY-MM periods, one row per product per period and matching product sets. Use nonnegative amounts in one currency with up to two decimals. The report reconciles changes in revenue, cost and fees. Business causes require additional evidence.

## Explore local translation routing

Model use is opt-in. You need a trusted local Ollama installation and matching model files. The supported Qwen2.5 1.5B and Meadow Translation 1.8B tags and digests are in [studio.py](src/mai/studio.py). To compare providers, provision both independently and check their terms. On macOS, build the optional language check with `mkdir -p build && swiftc -O scripts/language.swift -o build/language`.

```python
from mai.sdk import Runtime

with Runtime(models=True, language_helper="build/language",
             realtime=True, retry_translation=True) as app:
    result = app.run("翻译成英文", "请在 14:35 到达。")
    print(result["ok"], result.get("routes"))
    batch = app.translate_many([
        {"goal": "english", "text": "请在下午取件。"},
        {"goal": "chinese", "text": "The train leaves at 17:20."},
    ])
    for item in batch["items"]:
        print(item["status"], item["value"])
```

The optional dual_residency=True setting allows both eligible models to stay loaded when resources permit. It requires realtime=True and can increase memory use. Omit the helper outside macOS. Without a working helper, language checks may be unavailable. Use one session per serial caller. Catch `mai.TaskError` for rejected requests and inspect each returned status.

- A single request can use a cost estimate that includes possible recovery. Timing, capacity and prior validation outcomes influence the choice. Switching can increase latency even when fewer calls are needed.
- A batch groups independent translations and returns the original order. Submit up to 32 items, each at most 450 characters and 1,200 UTF-8 bytes. The entire batch shares a deadline. Keep dependent passages together.
- The included priors summarize past local trials and can be biased. Numeric and language checks miss semantic mistakes. Review outputs before use. Memory estimates are soft controls. See [routing](src/mai/routing.py), [real-time selection](src/mai/realtime.py) and [batch execution](src/mai/batch.py).

## Test and review

```sh
python -m pip install '.[document,plugins,guest]'
python -m unittest discover -s tests -v
```

These tests use synthetic inputs and service doubles by default. Environment-specific checks can skip. Leave live-test flags unset when sharing a model server. The SDK preview includes selected portable tests and aggregate priors. It excludes desktop bundles, model weights, original trial logs and the full research checkout. It cannot regenerate the historical calibration data. No universal speedup or accuracy guarantee is claimed.

Project initiated by Zeyuan Kang. See [citation metadata](CITATION.cff) and [third-party scope](THIRD_PARTY_NOTICES.md).
