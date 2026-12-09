# What MAI measures

MAI studies a practical question. When a local application has several permitted ways to finish a task, can it avoid an expensive model switch and still return an acceptable answer?

## Execution path

1. The host registers allowed operations. A dependency planner links the requested outputs to inputs. Exact calculations can finish without a model. A failed order check blocks dependent document work.
2. For translation, the scheduler filters installed models using permission, digest, memory and remaining time. A dedicated loopback Ollama process isolates model lifetimes from the usual desktop service. Use a trusted single-user machine.
3. With Runtime(realtime=True), the router estimates both first-pass success and the possible value of one retry. It uses aggregate counts from 76 historical prompt pairs plus bounded local validation feedback. The supplied tables initialize the policy. The private historical model outputs are excluded.
4. Scores use direction and simple features such as clocks, numeric strings and signed values. A failed structural check may trigger one other eligible model if retry_translation=True. A score is an ordering heuristic. It cannot certify meaning.
5. For a list of independent tasks, translate_many groups the initial choices by provider and restores input order. That reduces switching opportunities but can delay individual answers. It uses the batch policy and a single residency slot.

The SDK defaults to the earlier predictor for compatibility. Models, retries, response reuse and dual residency require explicit opt-in. Set models=True, realtime=True and retry_translation=True for the new single-slot policy. Add dual_residency=True to permit two models on demand. The reservation rises from 2048 to 3584 MiB. High system pressure at request entry can disable it. These are scheduler estimates. The in-process SDK has no hard memory cap. The benchmark bridge separately samples process-tree RSS with a 3072 MiB stop threshold.

## Reproduce a comparison

Use a trusted Mac with Swift tools and both pinned models already installed in Ollama. Check model terms independently. Install the checkout, then run the commands below. The live command starts local model processes, includes the larger dual-residency condition and writes translations to a new local file. Keep the output private until reviewed.

```sh
mkdir -p build
swiftc -O scripts/language.swift -o build/language
python benchmark.py build/run.jsonl --helper build/language
python benchmark.py build/run.jsonl
python benchmark.py build/run.jsonl --blind build/review
```

Keep the review key separate from the shuffled translations. An independent bilingual reviewer should check meaning, negation, names, numbers, timing, omissions and extra instructions before seeing model identities.

The same 32 synthetic prompts run twice per policy in shuffled blocks. Each arm starts a fresh process. Response reuse is disabled. A pass requires runtime acceptance and all predefined lexical anchors. The score can reject paraphrases and miss substantive mistakes. The 64 observations per policy contain only 32 distinct tasks. The script reports paired losses, end-to-end request latency including failures, loads, calls and sampled memory. RSS excludes any desktop window and can miss short peaks or GPU use. Swap is system-wide. Energy is unmeasured. Independent hardware and semantic replication are still needed.

## Local observations

The project measures the packaged worker on one Apple M1 Pro. The source runner invokes the same bridge with the installed Python interpreter. Startup costs can differ. Fixed-model controls and the legacy retry policy are included, and the larger reservation is reported separately.

Final build, macOS 26.1, 16 GiB, two installed quantized models. Each row contains 64 requests. Times are cumulative seconds. The dual row uses the larger reservation.

|Policy|Pass|Seconds|p95 ms|Loads|Peak RSS MiB|
|---|---:|---:|---:|---:|---:|
|Earlier adaptive retry|53|48.554|2694|14|1467.9|
|Previous predictor with retry|52|47.935|1987|19|1476.9|
|Recovery-aware single slot|53|42.889|1957|13|1474.9|
|Fixed Qwen|50|28.303|576|2|1335.9|
|Fixed Meadow|46|32.069|1064|2|1488.9|
|Recovery-aware dual slot|50|34.269|1353|4|2487.2|

The new single-slot policy gained one pass and lost none against the previous predictor. Against earlier adaptive retry it gained one and lost one. Fixed Qwen was faster with fewer passes. Dual residency increased peak memory and lost three passes versus the new single-slot policy.

An earlier full run before the image dependency upgrade produced the same aggregate pass counts. Single-slot times in that run were 46.963 s for earlier adaptive retry, 51.111 s for the previous predictor and 44.184 s for the new policy. Two blinded AI reviews of that run each accepted only 43 of 64 new-policy outputs, with 42 accepted by both. They can share biases and are not human judgments. No claim of semantic equivalence follows from the lexical score.

The new policy combines first-pass estimates and historical paired recovery counts. An alternative gets recovery credit only when admitted, enabled and estimated to fit the deadline. Candidates within 0.08 of the best projected score are compared by expected latency plus 3200 milliseconds times the score gap. These are engineering preferences. Inspect src/mai/realtime.py and the per-request routes. In the SDK the new mode requires realtime=True. Use retry_translation=True to reproduce the retry policy.
