# Project Implementation Plan and Development Record

## 1. Project overview

The Technical Debt Prioritization Framework analyzes a Git repository and ranks its source files by estimated maintenance risk. Its aim is to provide more context than a static code-quality score alone by combining code metrics, Git history, optional GitHub issue and pull-request context, and an optional semantic-analysis stage.

The project is implemented as a Python web application. The user submits a repository through a browser interface, the backend analyzes it, and the dashboard displays ranked files, scores, and explanations. Results can be downloaded as CSV or PDF. If no hosted language-model service is available, the system uses a local heuristic assessment instead.

This document describes what was implemented, how the system is organized, how it was evaluated, and the limits of the evidence. It is a development record, not a proposal for work that has not been done.

## 2. Goals and scope

### Goals

1. Accept a Git repository URL and analyze its tracked Python files.
2. Measure source-code properties and repository maintenance history.
3. Combine those signals into comparable baseline and context-aware rankings.
4. Explain file rankings and retain the method/provider provenance for semantic analysis.
5. Present results in a web dashboard and support downloadable reports.
6. Support multiple repositories in a batch.
7. Evaluate rankings against a chronological future bug-fix proxy without using future information as ranking input.
8. Keep the main analysis usable without paid LLM API access.

### Scope boundaries

- The completed experiment uses the built-in heuristic semantic analyzer, not a hosted LLM.
- The evaluation labels are files changed by commits classified as bug fixes using commit-message keywords. They are proxy labels, not confirmed defects.
- The recorded temporal evaluation includes two public repositories.
- GitHub issue/PR context is available for live analysis, but excluded from historical holdout scoring to avoid temporal leakage.
- The framework does not claim causal reduction in bugs, maintenance effort, or developer productivity.

## 3. Technology stack

| Area | Technologies |
|---|---|
| Backend and web API | Python, FastAPI, Uvicorn, Pydantic |
| Repository operations | GitPython |
| Static code analysis | Radon and project-specific code metrics |
| Numerical evaluation | NumPy, SciPy, pandas |
| Frontend | HTML, CSS, JavaScript, Jinja2, Chart.js, Tailwind CSS via CDN |
| Export | Python CSV generation and PDF reporting |
| Tests | Pytest |

The frontend is served by FastAPI; a separate Node.js build is not required.

## 4. System architecture

The backend is organized into API endpoints, models, and analysis services:

- `backend/app/main.py` creates the FastAPI application and serves the dashboard.
- `backend/app/api/analyze.py` and `backend/app/api/jobs.py` expose analysis, job-status, and export operations.
- `backend/app/models/` defines validated data structures for pipeline configuration, files, scores, analytics, explanations, and evaluation results.
- `backend/app/services/` contains the repository ingestion, analysis, scoring, explanation, and evaluation stages.
- `backend/app/templates/index.html` and `backend/app/static/` implement the browser UI.
- `backend/scripts/run_temporal_evaluation.py` runs the chronological holdout evaluation.
- `backend/scripts/evaluate_expert_labels.py` prepares or evaluates optional human-review labels.
- `backend/tests/` contains unit and integration tests.

### Analysis data flow

1. **Submit repository:** The user provides a Git URL and branch through the dashboard or API.
2. **Create analysis job:** The API starts a job and exposes status/progress for the browser to poll.
3. **Clone and inspect:** GitPython obtains the repository and tracked Python files.
4. **Extract history:** Per-file commit history is collected for churn, change frequency, age, contributors, and bug-fix-related signals.
5. **Analyze code:** Static metrics such as complexity, maintainability, duplication proxies, and code smells are computed.
6. **Load optional issue context:** For supported GitHub repositories, bounded issue/PR descriptions and discussion excerpts can be associated with files through commit references. Historical evaluation disables this live context.
7. **Assess semantic risk:** A configured provider may produce semantic assessments; otherwise the deterministic heuristic fallback is used. The evaluation runner also offers `--no-llm`, which disables hosted calls regardless of environment keys.
8. **Normalize and fuse:** Feature values are normalized, then combined into a static baseline and a proposed context-aware score using configured weights.
9. **Rank and explain:** Files are ordered by proposed risk, rank shifts are calculated, and human-readable explanations are created with available evidence.
10. **Display and export:** The dashboard shows results, comparisons, and charts; completed jobs can be exported as CSV or PDF.

## 5. Implementation stages

### Stage 1 — Data models and API foundation

Defined Pydantic models for pipeline configuration, file metrics, repository analytics, semantic assessments, risk scores, explanations, jobs, and evaluation output. Built FastAPI routes for health, analysis submission, job retrieval, and exports.

### Stage 2 — Repository and Git-history ingestion

Implemented Git repository cloning and tracked-file discovery. Added per-file history extraction with a configurable history limit and support for an analysis timestamp. The timestamp is used by historical evaluation so time-dependent features are computed relative to the cutoff rather than the current date.

### Stage 3 — Static analysis and repository analytics

Implemented source-code measurements and Git-derived analytics. Static measurements include complexity, maintainability, duplication proxies, and code-smell indicators. Repository signals include file churn, change frequency, contributor count, file age, and bug-fix-related history.

### Stage 4 — Optional semantic analysis and no-cost fallback

Added a semantic-analysis interface that can use configured OpenAI or Anthropic credentials. Provider, model, and analysis-source metadata are retained in the results. If no provider is configured or a call fails, the system falls back to a deterministic heuristic assessment.

For reproducible no-cost analysis, added the temporal runner’s `--no-llm` flag. It bypasses both hosted providers even if keys exist in the environment and records `llm_enabled: false` in the output.

### Stage 5 — Feature integration, normalization, and ranking

Joined static metrics and repository analytics by file, normalized their values, and combined them using the scoring/fusion service. Kept a static-only baseline so the proposed context-aware ranking can be compared with a simpler alternative.

### Stage 6 — Explanations and risk evaluation

Generated per-file rationales from assessment output and contributing features. Added rank-correlation measures and a risk-proxy evaluator that computes Precision@K, Recall@K, and NDCG@K for the baseline and proposed rankings.

### Stage 7 — GitHub issue and pull-request context

Implemented bounded retrieval of GitHub issue/PR metadata and discussion excerpts. Context can be linked to affected files through references in commit history and included in scoring/explanations and semantic prompts for live analyses. Retrieval is deliberately bounded and may be incomplete due to repository/API limits. The historical holdout runner disables current issue data to prevent temporal leakage.

### Stage 8 — Dashboard, batch runs, and exports

Implemented a browser dashboard for repository submission, progress tracking, result review, recent jobs, and baseline-versus-proposed rank visualization. Added support for batch submissions (up to ten repositories) and CSV/PDF downloads for completed results.

### Stage 9 — Chronological evaluation

Implemented a runner that:

- selects the latest first-parent commit on or before the requested cutoff date;
- analyzes the repository snapshot as of that commit;
- uses the cutoff timestamp for historical feature calculations;
- disables present-day issue context;
- gathers bug-fix-proxy outcomes only from the fixed future window;
- writes per-repository results, per-file ranks, macro-average metrics, and semantic provenance to JSON.

### Stage 10 — Independent-label tooling and documentation

Added tooling to generate a blinded reviewer CSV and evaluate adjudicated grades from at least two reviewers. The tool validates labels and calculates ranking metrics and paired reviewer agreement. The supplied template is blank; it is not used as ground truth in the completed experiment.

Documented setup, use, evaluation commands, provenance, and limitations in `README.md` and aligned `ABSTRACT.md` with the evidence actually available.

## 6. Evaluation method and recorded result

### Experiment configuration

| Parameter | Value |
|---|---|
| Repositories | `psf/requests`, `pallets/click` |
| Requested cutoff | 2023-01-01 |
| Snapshot selection | Latest first-parent commit on or before cutoff |
| Follow-up period | 365 days after each selected snapshot |
| Feature-history limit | 100 commits |
| Evaluation depth | K = 10 |
| Semantic analyzer | Heuristic fallback (`llm_enabled: false`) |
| Outcome proxy | Files changed by future commits whose messages match bug-fix keywords |

The reproducible report is `backend/results/temporal-evaluation-no-api-multi.json`. It records 35 analyzed files for `psf/requests` and 63 for `pallets/click`, for 98 files total.

### Macro-average ranking metrics

| Ranking | Precision@10 | Recall@10 | NDCG@10 |
|---|---:|---:|---:|
| Static baseline | 0.3000 | 0.4154 | 0.3717 |
| Proposed ranking | 0.4000 | 0.4923 | 0.6962 |

These are descriptive results for this two-repository proxy experiment. They do not establish generalization or causation.

## 7. Verification and tests

The project test suite was run from `backend` against the project’s own `tests` directory:

```powershell
python -m pytest tests -q
```

Recorded result: **213 passed**, with one Starlette/httpx deprecation warning. Tests cover API routes, pipeline stages, static analysis, Git ingestion, issue integration, scoring, explanations, LLM fallback behavior, exports, and evaluation utilities.

The `--no-llm` behavior was separately tested to ensure that configured environment keys do not trigger provider calls when the flag is selected. The two-repository temporal evaluation also completed successfully in that mode.

## 8. Running the project

From PowerShell:

```powershell
Set-Location -LiteralPath "C:\Users\windows\OneDrive\Desktop\project work\td-prioritization-framework\backend"
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest tests -q
```

Run the no-cost two-repository evaluation:

```powershell
python -m scripts.run_temporal_evaluation --repo https://github.com/psf/requests.git --repo https://github.com/pallets/click.git --cutoff-date 2023-01-01 --future-days 365 --history-commits 100 --k 10 --no-llm --output results\temporal-evaluation-no-api-multi.json
```

Start the web application:

```powershell
uvicorn app.main:app --reload --host 127.0.0.1 --port 8765
```

Then open `http://127.0.0.1:8765/` in a browser. Keep the terminal running while using the application. The evaluation runner requires internet access to clone the public repositories.

## 9. Security, privacy, and operational considerations

- API keys are read from process environment variables and must not be committed or shared in chat.
- If a hosted LLM provider is enabled, repository source snippets and linked issue/discussion excerpts may be sent to that provider. Only analyze material that is permitted to be shared.
- GitHub issue ingestion is bounded and may be incomplete; a successful request is not proof that every issue was retrieved.
- The no-cost `--no-llm` evaluation makes no hosted LLM calls.

## 10. Limitations and interpretation

1. **Proxy labels:** Bug-fix commits are identified by message keywords. This proxy can include false positives and miss bug fixes whose messages use different wording.
2. **Small repository sample:** Results are from two repositories and should not be generalized without broader validation.
3. **No expert ground truth:** The reviewer template exists, but qualified reviewers have not supplied judgments. No expert-labeled results are reported.
4. **No LLM experiment:** The completed evaluation deliberately used heuristic analysis. It does not substantiate model performance or the effect of LLM analysis.
5. **No causal claim:** Ranking metrics do not prove the framework reduced defects, maintenance cost, or developer effort.
6. **Issue data is excluded from temporal holdout:** Current issues and discussions are not valid historical evidence at the cutoff, so this data source is intentionally disabled for that experiment.

## 11. Deliverables

- Working FastAPI analysis application and browser dashboard.
- Repository ingestion, static analysis, Git analytics, optional GitHub issue context, scoring, ranking, explanations, and CSV/PDF exports.
- No-cost heuristic fallback and explicit no-LLM temporal evaluation mode.
- Two-repository chronological evaluation report.
- Test suite, setup instructions, evidence-matched abstract, and this implementation record.

