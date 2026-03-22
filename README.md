# testrepo

Repo for testing github.

## Benchmark catalog validation and execution

This repository validates benchmark manifests through `src/benchmark_runner.py` and evaluates them through a pluggable solver interface defined in `src/solver.py`.

The important change in this revision is that the default `algorithm` solver now routes through an explicit in-repo production inference entrypoint: `src.production_inference.predict_ticket`. That entrypoint now supports a real service-call path via environment configuration, while preserving the same typed `AlgorithmConfig`, `solver_config`, config fingerprinting, and JSON artifact shape for run-to-run comparability.

## Manifest schema

Each catalog JSON file must contain a top-level `cases` list. Every case must include:

- `id`: unique, non-empty string
- `input`: non-empty string containing the benchmark prompt/input
- `expected`: non-empty string containing the expected result

Additional fields may still be included in each case payload and are preserved in memory as catalog metadata.

## Solver interface

The runner accepts a named solver implementation via `--solver`. The repository currently includes:

- `builtin`: legacy deterministic demo solver kept for backwards compatibility
- `echo`: returns the input text unchanged after trimming whitespace
- `command`: generic external command runner, useful for ad hoc process-based experiments
- `algorithm`: production algorithm adapter that can use the default in-repo production entrypoint or a provided Python module/class/function while preserving the same typed config contract

## Production inference entrypoint

The production inference boundary lives in `src/production_inference.py` and currently exposes `predict_ticket`. That entrypoint now behaves like a production adapter:

- if `BENCHMARK_PRODUCTION_ENDPOINT` is set, it makes an HTTP `POST` call to the configured service
- if `BENCHMARK_PRODUCTION_API_KEY` is set, it sends a bearer token
- if no endpoint is configured, it falls back to the in-repo deterministic model in `src/support_triage.py`

The fallback model still scores incident text, resolves queue conflicts, assigns priority, and emits canonical JSON with:

- `priority`
- `queue`
- `next_action`

The included regression fixtures now look more like real benchmark seeds, including metadata and examples drawn from:

- incident postmortems
- customer escalations
- executive-reporting failures
- known false-positive / false-negative regressions

The harness still records the same metadata contract in `solver_config`, including:

- `algorithm_name`
- `algorithm_version`
- `mode`
- `router_version`
- `knowledge_base_version`
- `implementation_module`
- `implementation_callable`
- `config_fingerprint`

That means you can swap the implementation behind the adapter without breaking benchmark artifact comparability.

## Runtime usage

Run the benchmark entrypoint with a catalog path:

```bash
python -m src.benchmark_runner tests/fixtures/valid_catalog.json --solver builtin
```

Evaluate the default production inference entrypoint against the regression suite:

```bash
python -m src.benchmark_runner \
  tests/fixtures/algorithm_catalog.json \
  --solver algorithm \
  --algorithm-version v5 \
  --algorithm-mode production
```

Point the benchmark harness explicitly at the production module/callable boundary:

```bash
python -m src.benchmark_runner \
  tests/fixtures/module_algorithm_catalog.json \
  --solver algorithm \
  --algorithm-version v5 \
  --algorithm-mode production-module \
  --algorithm-module src.production_inference \
  --algorithm-callable predict_ticket
```

Use the service-backed path by configuring the production endpoint:

```bash
export BENCHMARK_PRODUCTION_ENDPOINT="https://your-inference-service.example.com/infer"
export BENCHMARK_PRODUCTION_API_KEY="token-if-needed"
python -m src.benchmark_runner \
  tests/fixtures/module_algorithm_catalog.json \
  --solver algorithm \
  --algorithm-version v5 \
  --algorithm-mode production-service \
  --algorithm-module src.production_inference \
  --algorithm-callable predict_ticket
```

Evaluate a custom local Python implementation while keeping the same benchmark/result contract:

```bash
python -m src.benchmark_runner \
  tests/fixtures/custom_module_catalog.json \
  --solver algorithm \
  --algorithm-version v10 \
  --algorithm-mode custom-module \
  --algorithm-module tests/fixtures/custom_algorithm_impl.py \
  --algorithm-callable solve
```

Use the production endpoint healthcheck before full benchmark runs:

```bash
export BENCHMARK_PRODUCTION_ENDPOINT="https://your-inference-service.example.com/infer"
export BENCHMARK_PRODUCTION_API_KEY="token-if-needed"
python -m src.production_inference --healthcheck-input "Monthly billing report shows duplicate invoice lines for annual renewals and finance cannot send statements."
```

Auto-export incident/regression sources into a versioned benchmark catalog:

```bash
python -m src.catalog_export \
  benchmarks/sources/incident_regressions.jsonl \
  benchmarks/generated/2026-03-staging-regressions.json \
  --catalog-version 2026-03-staging-regressions
```

Run the full release-validation flow against a configured staging/production endpoint:

```bash
export BENCHMARK_PRODUCTION_ENDPOINT="https://your-inference-service.example.com/infer"
export BENCHMARK_PRODUCTION_API_KEY="token-if-needed"
python -m src.release_validation \
  benchmarks/sources/incident_regressions.jsonl \
  benchmarks/generated/2026-03-staging-regressions.json \
  artifacts/2026-03-staging-regressions-results.json \
  --catalog-version 2026-03-staging-regressions \
  --algorithm-version v5
```

If you prefer not to export env vars manually, bootstrap or copy your own local file and pass it to the release validator:

Bootstrap a non-committed local env file before filling in the real values:

```bash
python -m src.bootstrap_release_validation_env --destination .env.production.local
```

That command now prints the exact release-validation command to run next. Release validation also fails fast if you leave the placeholder endpoint or API key unchanged, and the CLI echoes the same concrete next step when it blocks on placeholder credentials.

```bash
cp .env.production.example .env.production.local
python -m src.release_validation \
  benchmarks/sources/incident_regressions.jsonl \
  benchmarks/generated/2026-03-staging-regressions.json \
  artifacts/2026-03-staging-regressions-results.json \
  --catalog-version 2026-03-staging-regressions \
  --algorithm-version v5 \
  --env-file .env.production.local
```

A GitHub Actions workflow is also included at `.github/workflows/production-release-validation.yml` so the same flow can run in CI once `BENCHMARK_PRODUCTION_ENDPOINT` and `BENCHMARK_PRODUCTION_API_KEY` are configured as repository secrets.

Emit structured JSON output for downstream tooling and save it to disk:

```bash
python -m src.benchmark_runner \
  tests/fixtures/algorithm_catalog.json \
  --solver algorithm \
  --algorithm-version v5 \
  --format json \
  --results-output benchmark-results.json
```

The command:

- fails fast with a clear validation error before any benchmark execution can proceed if the manifest is malformed or contains duplicate case IDs
- executes each case with the selected solver
- tracks exact-match, normalized-match, and average similarity metrics in addition to pass/fail score
- records algorithm metadata and a config fingerprint for reproducibility when using the algorithm solver
- can load a real algorithm implementation from a local Python module/class/function while preserving the benchmark contract
- prints either human-readable text output or structured JSON output
- can persist JSON benchmark results to disk for later comparison or trend tracking
- returns exit code `0` when all cases pass, `1` when one or more cases fail, `2` for catalog validation failures, and `3` for solver execution failures

## The real next step

The next step is to point `BENCHMARK_PRODUCTION_ENDPOINT` at your staging or production inference backend, then start auto-exporting real incidents and regressions into benchmark catalogs so the service-backed path becomes part of release validation.

Concretely:

1. Connect `src.production_inference.predict_ticket` to the real staged or production endpoint and validate its auth/timeout behavior.
2. Keep `AlgorithmConfig`, `solver_config`, and the config fingerprint intact so historical JSON artifacts remain comparable.
3. Export benchmark cases from real postmortems, escalations, and false-positive / false-negative regressions into versioned catalogs.
4. Compare saved benchmark JSON outputs across versions in CI or release review.
5. Regenerate the versioned catalogs from your exported incident source files as part of the same release workflow.
6. Wire `.github/workflows/production-release-validation.yml` to your staging/prod secrets so the whole sequence runs automatically.
7. For local runs, keep a non-committed `.env.production.local` based on `.env.production.example` or `python -m src.bootstrap_release_validation_env`, then pass it with `--env-file`.
