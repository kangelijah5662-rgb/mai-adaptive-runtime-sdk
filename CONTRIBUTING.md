# Contributing

Follow the [code of conduct](CODE_OF_CONDUCT.md) and [security guidance](SECURITY.md).

Start with a minimal synthetic case. Install the test extras and run the suite described in the [README](README.md). Add a regression test and report skipped checks. Useful first tasks include documenting a rejected input, adding a multilingual failure case or comparing cold and warm timings.

For scheduling changes, keep permissions, inputs, deadlines, scoring and model versions fixed across controls. Include failures, elapsed time, load counts and memory. Separate service doubles from hardware runs. Leave unavailable energy measurements missing.

State the origin and licensing of contributions. Exclude credentials, private traces, weights and generated binaries. Discuss API changes before depending on them.
