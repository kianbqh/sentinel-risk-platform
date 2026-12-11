# Local scoring API check

On 11 December 2026 I ran the existing scoring handler through its localhost HTTP wrapper, with Moto emulating S3 and DynamoDB. The scorer used exported model version `04de8289783e` with 34 features and threshold `0.9999722811772073`.

The smoke check verified health, one successful score, retrieval of the identical stored prediction, a rejected negative amount and a missing-prediction response. It warmed the handler before the load test.

| 30-second synthetic workload | Measured result |
|---|---:|
| Target / achieved throughput | 50 / 50.0 req/s |
| Successful / attempted requests | 1,500 / 1,500 |
| Errors | 0 |
| Client latency p50 / p99 | 18.98 / 466.72 ms |
| Handler latency p50 / p99 | 14.76 / 435.66 ms |
| Cold starts during load | 0 |

These are warm localhost measurements from the Python HTTP wrapper and Moto, not API Gateway or Lambda latency. The retained tail latency is part of the result. The generator used its seed-7 synthetic fallback and the original constant-arrival schedule, with up to 64 concurrent requests. The repository's existing 13 module tests had passed before this local repair; application code was unchanged and those tests were not repeated.

The earlier controller had started a healthy server but could not probe it because `curl` was absent in the WSL environment and its error output was hidden. The local controller now probes with Python's standard-library HTTP client. The first repair attempt also exhausted a 60-second readiness window while Moto imports waited on cold disk pages; the repair launcher allowed up to 300 seconds. Neither failure required an application change. The final run completed successfully and both localhost listeners were closed afterward.

[Load report](loadtest_local.json), [HTTP smoke responses](smoke.json), [environment and source hashes](environment.json), [load-generator output](local-repair-loadtest.log), and [all 1,501 handler events](handler-events.jsonl.gz) retain the evidence. One event belongs to the initial score smoke, and 1,500 unique transaction events belong to the benchmark. The original generator saves aggregate client latency rather than individual client samples. AWS deployment and AWS measurements are separate work.

Absolute environment paths and private launcher locations in these public copies were replaced with placeholders or repository-relative paths. Measured values, all handler events, failure descriptions and the three historical model-version warnings are unchanged. The environment manifest hashes the public copies; original-copy hashes and private originals are retained for comparison.

A later publication-preparation check installed scikit-learn 1.9.1 to match the original serialized model, passed all 13 module checks with version inconsistencies treated as errors, and verified all 474 frozen scoring examples within 1e-9. That separate validation does not replace the original 1.10.0 environment or timings recorded here; the HTTP benchmark was not repeated.
