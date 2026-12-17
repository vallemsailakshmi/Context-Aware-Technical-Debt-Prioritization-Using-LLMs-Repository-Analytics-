# Technical Debt Prioritization Framework

A context-aware, full-stack engine designed to prioritize technical debt restructuring. This framework combines **Static Code Metrics**, **Repository Analytics (Git History)**, optional **LLM Semantic Analysis**, and a heuristic fallback to estimate and explain source-file maintenance risk. Results are rankings and exploratory risk proxies; they do not prove that the framework improves developer productivity or reduces bugs.

The project’s evidence-matched abstract is in [`ABSTRACT.md`](./ABSTRACT.md). The completed no-cost evaluation scope uses heuristic analysis and keyword-derived future bug-fix labels; no paid API access or human reviewer judgments are assumed.

The development stages, architecture, evaluation method, recorded results, verification, and limitations are documented in [`IMPLEMENTATION_PLAN.md`](./IMPLEMENTATION_PLAN.md).

## Features

- **Multi-Factor Fusion Engine**: Calculates technical debt severity by weighing complexity, duplication, historical churn frequency, bug-fix ratios, and AI-detected architectural smells.
- **Explainability**: Every prioritized file includes a human-readable explanation based on LLM output when configured, or heuristic analysis otherwise.
- **Git History Ingestion**: Parses over 3,000 commits via GitPython to model developer friction.
- **GitHub Issue/PR Context**: Resolves issue references in affected-file commit histories, retrieves issue titles, labels, descriptions, and a bounded number of discussion comments, and feeds that context into scoring, explanations, and LLM prompts.
- **Semantic Provenance**: Each result records whether an LLM or heuristic fallback produced its semantic assessment, including provider and model counts.
- **Risk-Proxy Evaluation**: Reports Precision@K, Recall@K, and NDCG@K for both the static baseline and proposed ranking. Includes an in-app retrospective proxy and a separate chronological holdout runner for future bug-fix commits.
- **Python-Native Dashboard**: A gorgeous Tailwind CSS frontend served directly from FastAPI via Jinja2 Templates (no Node.js necessary!).
- **Rank Shift Visualizer**: Built-in Chart.js scatter plots that compare baseline metrics against the Context-Aware rankings.
- **Batch Repository Analysis**: Submit up to 10 Git repository URLs in one run and follow each repository's progress independently.
- **Evaluations**: Utilizes `scipy.stats` to mathematically determine Spearman and Kendall rank correlation shifts.

## Tech Stack
- **Backend Core**: Python 3.11, FastAPI, Uvicorn 
- **Analysis Modules**: Radon (static metrics), GitPython (history), OpenAI/Anthropic SDKs (semantic evaluation)
- **Frontend Layer**: HTML5, Vanilla JS, Tailwind CSS (via CDN), Chart.js
- **Testing**: Pytest

## Running the Application

This project does **not** require Node.js for the frontend. Everything is bundled inside the FastAPI server.

1. **Install python packages**
```bash
cd backend
pip install -r requirements.txt
```

2. **Supply API Keys (Optional)**
Set credentials in the environment of the terminal that will run Uvicorn. Do not commit secrets or paste them into chat. The project reads environment variables directly; it does not load a `.env` file automatically.

PowerShell:
```powershell
$env:OPENAI_API_KEY = "<your-key>"
$env:GITHUB_TOKEN = "<optional-read-only-token>"
```

Bash:
```bash
export OPENAI_API_KEY="<your-key>"
export GITHUB_TOKEN="<optional-read-only-token>"
```

OpenAI uses `gpt-4o-mini`; Anthropic can be selected with `ANTHROPIC_API_KEY` and uses `claude-sonnet-4-20250514`. With no working LLM credential, the app records heuristic fallback results instead. Public GitHub issue context works without authentication within GitHub's unauthenticated API limits; `GITHUB_TOKEN` (or `GH_TOKEN`) is optional and recommended for batch runs. Per repository, the app reads the 100 most recently updated issue/PR records, selects up to 20 commit-referenced records, falls back to at most five individual lookups for older references, and fetches up to three comments from each of at most three related discussions. Rate-limit and partial-context warnings are recorded with the result. Non-GitHub issue trackers are not currently supported.

When an LLM key is configured, source-code snippets and linked GitHub issue/discussion excerpts are sent to that provider for analysis. Do not enable a hosted provider for repositories or discussions that you are not permitted to share with it.

3. **Run the server**
```bash
uvicorn app.main:app --reload
```

4. **Navigate to the UI**
Open `http://localhost:8000/` in your browser. Paste one or more Git repository URLs into the URL box, with one URL per line (up to 10), then select the branch and click **Start Analysis**. Each repository is submitted as a separate analysis job. The dashboard shows each job's progress; when the batch finishes, the latest successful analysis is displayed, and all completed jobs are available in Recent Analyses.

For example:
```text
https://github.com/pallets/click.git
https://github.com/psf/requests.git
git@github.com:owner/private-repository.git
```

## Evaluation Scope and Limitations

The dashboard's built-in risk proxy compares the static-only baseline and proposed ranking against bug-fix commits in the same history window. It is retrospective and must not be presented as independent validation.

For a chronological prospective proxy across repositories, run the holdout workflow from `backend`:

```bash
python -m scripts.run_temporal_evaluation --repo https://github.com/psf/requests.git --repo https://github.com/pallets/click.git --cutoff-date 2023-01-01 --future-days 365 --history-commits 100 --k 10 --no-llm --output temporal-evaluation.json
```

The workflow chooses the latest first-parent commit on or before the requested cutoff, ranks the files as they existed at that commit, and measures the rankings against bug-fix commits in the following fixed window. Ranking features use up to 500 commits preceding the cutoff by default (`--history-commits` adjusts this window); future labels are collected from the full history. It uses a temporary clone/worktree, uses the cutoff time for recency features, and disables current GitHub issue context to avoid temporal leakage. Configure `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` locally if you want LLM-assisted historical-snapshot runs; the JSON report records provider/model counts and heuristic fallback. No credentials are included in the report.

Use `--no-llm` for a no-cost run that explicitly disables all hosted LLM calls, even if an API key is present in the environment. The static analysis, heuristic scoring, ranking, and temporal evaluation continue to run; the report records `llm_enabled: false` and heuristic fallback counts. Results from this mode must not be described as an experiment demonstrating LLM performance.

This is a reproducible prospective proxy, not expert-verified defect ground truth: outcomes are still classified from commit-message keywords and do not prove causal impact or actual maintenance cost. The project’s completed research scope and conclusions are documented in [`ABSTRACT.md`](./ABSTRACT.md) and limited to the no-cost, heuristic-based two-repository experiment. Larger repository samples, expert-reviewed labels, and hosted-provider experiments are optional extensions for future work, not prerequisites for running or reproducing the completed no-cost project.

The completed no-API two-repository evaluation uses public repository histories, the 2023-01-01 cutoff, a 365-day outcome window, and a 100-commit feature-history limit. Its report includes per-file ranks and is available at [`backend/results/temporal-evaluation-no-api-multi.json`](./backend/results/temporal-evaluation-no-api-multi.json). An optional blank 98-file review sheet is available at [`backend/results/expert-labels.csv`](./backend/results/expert-labels.csv); it contains no expert judgments and is not used to calculate the reported metrics.

The no-API two-repository run is recorded in [`backend/results/temporal-evaluation-no-api-multi.json`](./backend/results/temporal-evaluation-no-api-multi.json). It analyzed 35 files in `psf/requests` and 63 in `pallets/click` using heuristic fallback only (`llm_enabled: false`). The macro Precision@10, Recall@10, and NDCG@10 were 0.30, 0.4154, and 0.3717 for the static baseline, versus 0.40, 0.4923, and 0.6962 for the proposed ranking. This is an exploratory, keyword-derived bug-fix proxy and does not demonstrate LLM performance or expert-verified risk.

### LLM and GitHub integration verification

The analysis runner can use `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` from its process environment and records per-repository LLM/fallback file counts and provider/model names. Hosted model access is optional. The reported no-cost evaluation deliberately used `--no-llm`; its results do not demonstrate LLM performance. No paid API call is needed to run the app or reproduce the no-cost evaluation.

GitHub issue integration is exercised against the live public API when the quota permits it. It maps commit-referenced issues to changed files, includes bounded discussion text, and records warnings for unavailable context. `GITHUB_TOKEN` or `GH_TOKEN` is recommended for a fresh run. Do not treat a successful issue lookup as evidence that every repository issue was retrieved; the ingestion is deliberately bounded.

### Optional expert-reviewed labels

For a future study that has access to qualified reviewers, a blinded review template can be generated from a temporal-evaluation report:

```bash
python -m scripts.evaluate_expert_labels --results results/temporal-evaluation.json --template results/expert-labels.csv
```

If used, at least two reviewers should independently label each file before seeing its ranking. Suggested ordinal rubric: **0** = no identified technical-debt/maintenance risk; **1** = low risk with limited evidence; **2** = moderate risk with concrete maintenance/defect evidence; **3** = high risk with strong evidence of recurring defects, costly changes, or blocked maintenance. Record evidence in `review_basis`, resolve disagreements, and enter the adjudicated `0`–`3` grade. Do not fill missing labels with guessed or commit-keyword-derived values.

Evaluate adjudicated labels and report paired-reviewer exact agreement:

```bash
python -m scripts.evaluate_expert_labels --results results/temporal-evaluation.json --labels results/expert-labels.csv --output results/expert-evaluation.json
```

The evaluator rejects missing adjudicated grades, invalid labels, duplicate file annotations, and labels for files absent from the recorded rankings. It reports Precision@K, Recall@K, and graded NDCG@K for both rankings, plus label coverage and exact agreement for paired reviewer grades. Expert-reviewed evaluation is not part of the completed no-cost study, and no expert-ground-truth results are claimed.

## API Specification

**`POST /api/jobs`**
Submits a repository to be analyzed.
```json
{
    "repo_url": "https://github.com/owner/repo.git",
    "branch": "main",
    "shallow_clone": true
}
```

**`GET /api/jobs/{job_id}`**
Polls the results of an async background analysis job. Returns status string, progress string, and upon completion, the `PipelineResult` object containing the ranked artifacts.
