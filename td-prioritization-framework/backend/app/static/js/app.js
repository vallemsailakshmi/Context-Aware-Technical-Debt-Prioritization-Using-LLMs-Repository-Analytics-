// Frontend Integration Logic

document.addEventListener('DOMContentLoaded', () => {
    const form = document.getElementById('analysisForm');
    const analyzeBtn = document.getElementById('analyzeBtn');
    const statusSection = document.getElementById('statusSection');
    const statusText = document.getElementById('statusText');
    const loader = document.getElementById('loader');
    const progressContainer = document.getElementById('progressContainer');
    const batchStatusList = document.getElementById('batchStatusList');

    const resultsSection = document.getElementById('resultsSection');
    const statFiles = document.getElementById('statFiles');
    const statSpearman = document.getElementById('statSpearman');
    const statShifted = document.getElementById('statShifted');
    const tableContainer = document.getElementById('tableContainer');
    const tableBody = document.getElementById('rankingTableBody');
    const chartContainer = document.getElementById('chartContainer');

    const tabRanking = document.getElementById('tabRanking');
    const tabShifts = document.getElementById('tabShifts');
    const exportCsvBtn = document.getElementById('exportCsvBtn');
    const exportPdfBtn = document.getElementById('exportPdfBtn');
    const weightStatic = document.getElementById('weightStatic');
    const weightRepo = document.getElementById('weightRepo');
    const weightSemantic = document.getElementById('weightSemantic');
    const applyWeightsBtn = document.getElementById('applyWeightsBtn');
    const resetWeightsBtn = document.getElementById('resetWeightsBtn');
    const historySection = document.getElementById('historySection');
    const historyError = document.getElementById('historyError');
    const historyList = document.getElementById('historyList');
    const comparisonSection = document.getElementById('comparisonSection');
    const comparisonA = document.getElementById('comparisonA');
    const comparisonB = document.getElementById('comparisonB');
    const compareAnalysesBtn = document.getElementById('compareAnalysesBtn');
    const comparisonResult = document.getElementById('comparisonResult');
    const rankingSearch = document.getElementById('rankingSearch');
    const riskFilter = document.getElementById('riskFilter');
    const sortOrder = document.getElementById('sortOrder');
    const detailModal = document.getElementById('detailModal');
    const detailTitle = document.getElementById('detailTitle');
    const detailBody = document.getElementById('detailBody');
    const closeDetailModal = document.getElementById('closeDetailModal');

    let currentJobId = null;
    let currentJobReady = false;
    let pollInterval = null;
    let lastResult = null;
    let scatterChart = null;
    let historyJobs = [];
    let batchJobs = [];
    let isPollingBatch = false;

    const defaultExportLabel = exportCsvBtn.innerHTML;
    const defaultPdfExportLabel = exportPdfBtn.innerHTML;

    function escapeHtml(value) {
        return String(value ?? '').replace(/[&<>"']/g, character => ({
            '&': '&amp;',
            '<': '&lt;',
            '>': '&gt;',
            '"': '&quot;',
            "'": '&#39;',
        })[character]);
    }

    function setExportButtonsDisabled(disabled) {
        exportCsvBtn.disabled = disabled;
        exportCsvBtn.classList.toggle('opacity-50', disabled);
        exportCsvBtn.classList.toggle('cursor-not-allowed', disabled);
        exportPdfBtn.disabled = disabled;
        exportPdfBtn.classList.toggle('opacity-50', disabled);
        exportPdfBtn.classList.toggle('cursor-not-allowed', disabled);
    }

    function setWeightControlsDisabled(disabled) {
        applyWeightsBtn.disabled = disabled;
        resetWeightsBtn.disabled = disabled;
        [applyWeightsBtn, resetWeightsBtn].forEach(button => {
            button.classList.toggle('opacity-50', disabled);
            button.classList.toggle('cursor-not-allowed', disabled);
        });
    }

    function handleError(msg) {
        statusText.innerText = `Error: ${msg}`;
        statusText.className = 'text-red-400 mt-1 font-semibold';
        loader.classList.add('hidden');
        setExportButtonsDisabled(true);
        setWeightControlsDisabled(true);
        analyzeBtn.disabled = false;
        analyzeBtn.classList.remove('opacity-50', 'cursor-not-allowed');
    }

    function isValidRepositoryUrl(value) {
        if (/^[\w.-]+@[\w.-]+:[^\s]+$/.test(value)) return true;
        try {
            const parsed = new URL(value);
            return ['http:', 'https:', 'ssh:', 'git:'].includes(parsed.protocol)
                && Boolean(parsed.hostname);
        } catch {
            return false;
        }
    }

    function renderBatchStatus() {
        batchStatusList.replaceChildren();
        batchJobs.forEach(job => {
            const item = document.createElement('li');
            item.className = 'rounded bg-gray-900/60 px-3 py-2';
            const repository = document.createElement('span');
            repository.className = 'font-medium text-gray-100';
            repository.textContent = job.repoUrl;
            const state = document.createElement('span');
            state.className = 'ml-2 text-gray-400';
            state.textContent = job.pollError
                ? `Status check failed; retrying (${job.pollError})`
                : (job.progress || job.status || 'Submitting');
            item.append(repository, state);
            batchStatusList.appendChild(item);
        });
    }

    function finishBatch() {
        if (pollInterval) clearInterval(pollInterval);
        pollInterval = null;
        const completedJobs = batchJobs.filter(job => job.status === 'completed' && job.result);
        const failedCount = batchJobs.filter(job => job.status === 'failed').length;
        loader.classList.add('hidden');
        analyzeBtn.disabled = false;
        analyzeBtn.classList.remove('opacity-50', 'cursor-not-allowed');

        if (completedJobs.length) {
            const latest = completedJobs[completedJobs.length - 1];
            currentJobId = latest.job_id;
            currentJobReady = true;
            lastResult = latest.result;
            renderResults(latest.result);
            updateWeightInputsFromJob(latest);
            setExportButtonsDisabled(!(latest.result.artifacts && latest.result.artifacts.length > 0));
            setWeightControlsDisabled(false);
        } else {
            currentJobId = null;
            currentJobReady = false;
            setExportButtonsDisabled(true);
            setWeightControlsDisabled(true);
        }

        statusText.innerText = `Batch complete: ${completedJobs.length} succeeded, ${failedCount} failed out of ${batchJobs.length}.`;
        statusText.className = failedCount || completedJobs.length !== batchJobs.length
            ? 'text-yellow-400 mt-1 font-semibold'
            : 'text-emerald-400 mt-1 font-semibold';
        loadHistory();
    }

    async function pollBatch() {
        if (isPollingBatch) return;
        isPollingBatch = true;
        try {
            await Promise.all(batchJobs.filter(job => job.job_id && !['completed', 'failed'].includes(job.status)).map(async job => {
                try {
                    const response = await fetch(`/api/jobs/${job.job_id}`);
                    if (!response.ok) throw new Error(`Request failed (${response.status})`);
                    const latest = await response.json();
                    job.status = latest.status;
                    job.progress = latest.progress || `Status: ${latest.status}`;
                    job.result = latest.result;
                    job.config = latest.config;
                    job.pollError = '';
                } catch (error) {
                    job.pollError = error.message;
                }
            }));
        } finally {
            isPollingBatch = false;
        }

        renderBatchStatus();
        const finished = batchJobs.length > 0
            && batchJobs.every(job => !job.job_id || ['completed', 'failed'].includes(job.status));
        if (finished) finishBatch();
        else {
            const completed = batchJobs.filter(job => job.status === 'completed').length;
            const failed = batchJobs.filter(job => job.status === 'failed').length;
            statusText.innerText = `Analyzing repositories: ${completed + failed}/${batchJobs.length} finished (${completed} succeeded, ${failed} failed).`;
        }
    }

    function updateWeightInputsFromJob(job) {
        const weights = job && job.config && job.config.weights ? job.config.weights : {
            proposed_static: 35,
            proposed_repo: 35,
            proposed_llm: 30,
        };
        weightStatic.value = weights.proposed_static ?? weights.static ?? 35;
        weightRepo.value = weights.proposed_repo ?? weights.repo ?? 35;
        weightSemantic.value = weights.proposed_llm ?? weights.semantic ?? 30;
    }

    function getRiskColor(level) {
        if (level === 'High') return 'bg-red-900/50 text-red-400 border border-red-800';
        if (level === 'Medium') return 'bg-yellow-900/50 text-yellow-400 border border-yellow-800';
        return 'bg-green-900/50 text-green-400 border border-green-800';
    }

    function openArtifactDetail(artifact) {
        const factors = (artifact.explanation && artifact.explanation.contributing_factors) || [];
        const factorHtml = factors.length
            ? factors.map(f => `<li><strong>${escapeHtml(f.factor)}</strong>: ${escapeHtml(f.normalized_value ?? 'n/a')} (weighted contribution: ${escapeHtml(f.contribution ?? 'n/a')})</li>`).join('')
            : '<li>No contributing factors recorded.</li>';
        const rawFeatures = artifact.normalized_features_raw || {};
        const normalizedFeatures = artifact.normalized_features_norm || {};
        const linkedIssues = Array.isArray(artifact.linked_issues) ? artifact.linked_issues : [];
        const issueHtml = linkedIssues.length
            ? linkedIssues.map(issue => {
                const issueUrl = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/(?:issues|pull)\/\d+$/.test(issue.url || '')
                    ? issue.url
                    : null;
                const title = `#${issue.number} ${issue.title || 'Untitled issue'}`;
                const issueTitle = issueUrl
                    ? `<a href="${escapeHtml(issueUrl)}" target="_blank" rel="noopener noreferrer" class="text-blue-300 hover:text-blue-200">${escapeHtml(title)}</a>`
                    : escapeHtml(title);
                const labels = Array.isArray(issue.labels) && issue.labels.length
                    ? ` · labels: ${escapeHtml(issue.labels.join(', '))}`
                    : '';
                const discussion = issue.discussion_excerpt
                    ? `<p class="mt-1 text-xs text-gray-400 whitespace-pre-line">${escapeHtml(issue.discussion_excerpt)}</p>`
                    : '';
                return `<li>${issueTitle} <span class="text-gray-400">(${escapeHtml(issue.state || 'unknown')}${labels})</span>${discussion}</li>`;
            }).join('')
            : '<li>No linked GitHub issues or pull requests were found for this file.</li>';
        const featureKeys = Array.from(new Set([...Object.keys(rawFeatures), ...Object.keys(normalizedFeatures)])).sort();
        const featureRows = featureKeys.length
            ? featureKeys.map(key => {
                const rawValue = rawFeatures[key];
                const normalizedValue = normalizedFeatures[key];
                const displayValue = value => value === undefined
                    ? 'n/a'
                    : (value !== null && typeof value === 'object' ? JSON.stringify(value) : value);
                return `<tr class="border-b border-gray-700"><td class="py-2 pr-4">${escapeHtml(key)}</td><td class="py-2 pr-4">${escapeHtml(displayValue(rawValue))}</td><td class="py-2">${escapeHtml(displayValue(normalizedValue))}</td></tr>`;
            }).join('')
            : '<tr><td colspan="3" class="py-2 text-gray-500">No feature evidence recorded.</td></tr>';

        detailTitle.textContent = artifact.file_path || 'File details';
        detailBody.innerHTML = `
            <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div><strong>Risk</strong><div>${escapeHtml(artifact.risk_level)}</div></div>
                <div><strong>Priority score</strong><div>${Number(artifact.proposed_priority.score).toFixed(4)}</div></div>
                <div><strong>Analysis method</strong><div>${escapeHtml(artifact.analysis_method || 'unknown')}</div></div>
                <div><strong>LLM provider / model</strong><div>${escapeHtml(artifact.analysis_provider || 'Not used')} ${escapeHtml(artifact.analysis_model || '')}</div></div>
                <div><strong>Baseline rank</strong><div>#${Number(artifact.baseline_priority.rank)}</div></div>
                <div><strong>Proposed rank</strong><div>#${Number(artifact.proposed_priority.rank)}</div></div>
                <div><strong>Rank shift</strong><div>${artifact.rank_shift > 0 ? '▲ moved up ' + Number(artifact.rank_shift) : artifact.rank_shift < 0 ? '▼ moved down ' + Math.abs(Number(artifact.rank_shift)) : '= unchanged'}</div></div>
            </div>
            <div class="mt-4">
                <h4 class="font-semibold text-gray-100 mb-2">Why this changed</h4>
                <p>${escapeHtml(artifact.explanation ? artifact.explanation.rationale : 'No rationale available.')}</p>
            </div>
            <div class="mt-4">
                <h4 class="font-semibold text-gray-100 mb-2">Contributing factors</h4>
                <ul class="list-disc pl-5">${factorHtml}</ul>
            </div>
            <div class="mt-4">
                <h4 class="font-semibold text-gray-100 mb-2">Linked GitHub issues and discussions</h4>
                <ul class="list-disc pl-5 space-y-2">${issueHtml}</ul>
            </div>
            <div class="mt-4">
                <h4 class="font-semibold text-gray-100 mb-2">Feature evidence</h4>
                <div class="overflow-x-auto">
                    <table class="w-full text-left text-xs">
                        <thead><tr class="border-b border-gray-600"><th class="py-2 pr-4">Feature</th><th class="py-2 pr-4">Raw</th><th class="py-2">Normalized</th></tr></thead>
                        <tbody>${featureRows}</tbody>
                    </table>
                </div>
            </div>
        `;
        detailModal.classList.remove('hidden');
    }

    closeDetailModal.addEventListener('click', () => {
        detailModal.classList.add('hidden');
    });

    detailModal.addEventListener('click', (event) => {
        if (event.target === detailModal) {
            detailModal.classList.add('hidden');
        }
    });

    async function loadHistory() {
        try {
            const response = await fetch('/api/jobs');
            if (!response.ok) throw new Error(`History request failed (${response.status}).`);
            const jobs = await response.json();
            historyJobs = jobs.filter(job => job.result && job.result.artifacts);
            historyError.textContent = '';
            historyError.classList.add('hidden');
            renderHistory(historyJobs);
            renderComparisonOptions(historyJobs);
        } catch (error) {
            console.error('History load failed', error);
            historySection.classList.remove('hidden');
            historyError.textContent = `Unable to load analysis history: ${error.message}`;
            historyError.classList.remove('hidden');
        }
    }

    function renderHistory(jobs) {
        if (!jobs.length) {
            historySection.classList.add('hidden');
            return;
        }

        historySection.classList.remove('hidden');
        historyList.innerHTML = jobs.slice(0, 6).map(job => {
            const result = job.result || {};
            const repo = (result.repo_url || job.config?.repo_url || 'unknown').replace(/^https?:\/\//, '');
            const commit = (result.commit_sha || 'unknown').slice(0, 8);
            return `
                <div class="bg-gray-800 border border-gray-700 rounded-xl p-4">
                    <div class="flex items-center justify-between mb-2">
                        <span class="px-2 py-1 rounded text-xs ${job.status === 'completed' ? 'bg-emerald-900/40 text-emerald-300' : 'bg-yellow-900/40 text-yellow-300'}">${escapeHtml(job.status)}</span>
                        <small class="text-gray-500">${escapeHtml(new Date(job.created_at).toLocaleDateString())}</small>
                    </div>
                    <div class="text-sm font-medium text-gray-100 truncate">${escapeHtml(repo)}</div>
                    <div class="mt-2 text-xs text-gray-400">Commit: ${escapeHtml(commit)}</div>
                    <div class="mt-2 text-xs text-gray-400">Files: ${result.total_files_analyzed || 0}</div>
                    <button type="button" data-open-job="${escapeHtml(job.job_id)}" class="mt-4 w-full bg-gray-700 hover:bg-gray-600 rounded-lg py-2 text-sm text-white">Open</button>
                </div>
            `;
        }).join('');

        historyList.querySelectorAll('[data-open-job]').forEach(button => {
            button.addEventListener('click', async () => {
                const jobId = button.getAttribute('data-open-job');
                try {
                    const response = await fetch(`/api/jobs/${jobId}`);
                    if (!response.ok) throw new Error('Job not available');
                    const job = await response.json();
                    if (job.result) {
                        if (pollInterval) clearInterval(pollInterval);
                        pollInterval = null;
                        currentJobId = job.job_id;
                        currentJobReady = job.status === 'completed';
                        lastResult = job.result;
                        renderResults(job.result);
                        updateWeightInputsFromJob(job);
                        setExportButtonsDisabled(!(job.result.artifacts && job.result.artifacts.length > 0));
                        setWeightControlsDisabled(false);
                        loader.classList.add('hidden');
                        statusSection.classList.remove('hidden');
                        analyzeBtn.disabled = false;
                        analyzeBtn.classList.remove('opacity-50', 'cursor-not-allowed');
                        statusText.innerText = 'Loaded historical analysis';
                        statusText.className = 'text-emerald-400 mt-1 font-semibold';
                    }
                } catch (error) {
                    console.error('Open job failed', error);
                    statusSection.classList.remove('hidden');
                    statusText.innerText = `Unable to open analysis: ${error.message}`;
                    statusText.className = 'text-red-400 mt-1 font-semibold';
                }
            });
        });
    }

    function renderComparisonOptions(jobs) {
        if (!jobs.length) {
            comparisonSection.classList.add('hidden');
            return;
        }

        comparisonSection.classList.remove('hidden');
        const options = jobs.map(job => `<option value="${escapeHtml(job.job_id)}">${escapeHtml(job.result?.repo_url || job.config?.repo_url || 'Unknown repo')} (${escapeHtml(job.result?.commit_sha || 'n/a')})</option>`).join('');
        comparisonA.innerHTML = options;
        comparisonB.innerHTML = options;
        if (comparisonA.options.length > 1) comparisonB.selectedIndex = 1;
    }

    function renderChart(result) {
        if (scatterChart) scatterChart.destroy();
        scatterChart = null;
        if (!result || !result.artifacts || !result.artifacts.length) return;

        const canvas = document.getElementById('scatterChart');
        if (!canvas) return;
        const ctx = canvas.getContext('2d');
        const dataPoints = result.artifacts.map(a => ({
            x: a.baseline_priority.rank,
            y: a.proposed_priority.rank,
            _artifact: a
        }));

        scatterChart = new Chart(ctx, {
            type: 'scatter',
            data: {
                datasets: [{
                    label: 'Files',
                    data: dataPoints,
                    backgroundColor: 'rgba(59, 130, 246, 0.7)',
                    borderColor: 'rgba(59, 130, 246, 1)',
                    pointRadius: 5,
                    pointHoverRadius: 8
                }, {
                    label: 'No Shift (Diagonal)',
                    data: [{ x: 1, y: 1 }, { x: Math.max(1, result.total_files_analyzed), y: Math.max(1, result.total_files_analyzed) }],
                    type: 'line',
                    borderColor: 'rgba(156, 163, 175, 0.5)',
                    borderDash: [5, 5],
                    fill: false,
                    pointRadius: 0
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                color: '#9CA3AF',
                scales: {
                    x: {
                        title: { display: true, text: 'Baseline Rank', color: '#9CA3AF' },
                        grid: { color: 'rgba(75, 85, 99, 0.2)' },
                        reverse: true
                    },
                    y: {
                        title: { display: true, text: 'Proposed Rank (Context-Aware)', color: '#9CA3AF' },
                        grid: { color: 'rgba(75, 85, 99, 0.2)' },
                        reverse: true
                    }
                },
                plugins: {
                    tooltip: {
                        callbacks: {
                            label: function (context) {
                                if (context.datasetIndex === 1) return null;
                                const pt = context.raw;
                                return pt._artifact.file_path + ` (Diff: ${pt._artifact.rank_shift})`;
                            }
                        }
                    }
                }
            }
        });
    }

    function renderResults(result) {
        if (!result) return;
        lastResult = result;

        const evaluation = result.evaluation || {};
        const semantic = result.semantic_analysis || {};
        const artifactMethods = Array.isArray(result.artifacts) ? result.artifacts : [];
        const semanticSummary = document.getElementById('semanticAnalysisSummary');
        if (semanticSummary) {
            const providers = Object.entries(semantic.provider_counts || {}).map(([name, count]) => `${name}: ${count}`).join(', ') || 'none';
            const models = Object.entries(semantic.model_counts || {}).map(([name, count]) => `${name}: ${count}`).join(', ') || 'none';
            const recordedSemanticCount = Number(semantic.llm_analyzed_files || 0) + Number(semantic.heuristic_fallback_files || 0);
            const llmCount = recordedSemanticCount > 0
                ? Number(semantic.llm_analyzed_files || 0)
                : artifactMethods.filter(artifact => artifact.analysis_method === 'llm_api').length;
            const fallbackCount = recordedSemanticCount > 0
                ? Number(semantic.heuristic_fallback_files || 0)
                : artifactMethods.filter(artifact => artifact.analysis_method === 'heuristic_fallback').length;
            semanticSummary.textContent = `LLM analyzed: ${llmCount}; heuristic fallback: ${fallbackCount}. Providers: ${providers}. Models: ${models}.`;
        }
        const riskProxy = evaluation.risk_proxy;
        const riskProxySummary = document.getElementById('riskProxySummary');
        const riskProxyCaveat = document.getElementById('riskProxyCaveat');
        if (riskProxySummary) {
            if (riskProxy) {
                const proposed = riskProxy.proposed || {};
                const baseline = riskProxy.static_baseline || {};
                riskProxySummary.textContent = `Files with bug-fix labels: ${riskProxy.positive_file_count || 0}/${riskProxy.labeled_file_count || 0}. At K=${riskProxy.k || 10}, proposed NDCG ${Number(proposed.ndcg_at_k || 0).toFixed(3)} vs static ${Number(baseline.ndcg_at_k || 0).toFixed(3)}; precision ${Number(proposed.precision_at_k || 0).toFixed(3)} vs ${Number(baseline.precision_at_k || 0).toFixed(3)}.`;
                if (riskProxyCaveat) riskProxyCaveat.textContent = riskProxy.limitation || '';
            } else {
                riskProxySummary.textContent = 'No historical bug-fix risk proxy was available.';
                if (riskProxyCaveat) riskProxyCaveat.textContent = evaluation.note || '';
            }
        }
        const spearman = typeof evaluation.spearman_correlation === 'number' ? evaluation.spearman_correlation : 0;
        statFiles.innerText = result.total_files_analyzed || 0;
        statSpearman.innerText = Number(spearman).toFixed(2);

        if (Array.isArray(evaluation.most_reprioritized) && evaluation.most_reprioritized.length > 0) {
            const top = evaluation.most_reprioritized[0];
            statShifted.innerText = top.file_path ? (top.file_path.split('/').pop() || top.file_path) : 'None';
            statShifted.title = `Shifted from ${top.baseline_rank} to ${top.proposed_rank}`;
        } else {
            statShifted.innerText = 'None';
            statShifted.title = '';
        }

        resultsSection.classList.remove('hidden');

        const searchValue = (rankingSearch.value || '').toLowerCase();
        const riskValue = riskFilter.value || 'all';
        const sortValue = sortOrder.value || 'rank';

        let artifacts = [...(result.artifacts || [])];
        artifacts = artifacts.filter(art => {
            const filePath = (art.file_path || '').toLowerCase();
            const matchesSearch = !searchValue || filePath.includes(searchValue);
            const matchesRisk = riskValue === 'all' || art.risk_level === riskValue;
            return matchesSearch && matchesRisk;
        });

        if (sortValue === 'score') {
            artifacts.sort((a, b) => (b.proposed_priority.score || 0) - (a.proposed_priority.score || 0));
        } else if (sortValue === 'complexity') {
            artifacts.sort((a, b) => ((a.normalized_features_norm && a.normalized_features_norm.complexity_avg) || 0) - ((b.normalized_features_norm && b.normalized_features_norm.complexity_avg) || 0));
        } else if (sortValue === 'churn') {
            artifacts.sort((a, b) => ((a.normalized_features_norm && a.normalized_features_norm.churn) || 0) - ((b.normalized_features_norm && b.normalized_features_norm.churn) || 0));
        } else {
            artifacts.sort((a, b) => (a.proposed_priority.rank || 0) - (b.proposed_priority.rank || 0));
        }

        tableBody.innerHTML = '';

        artifacts.forEach((art) => {
            const riskColor = getRiskColor(art.risk_level);
            const factors = (art.explanation && art.explanation.contributing_factors) || [];
            const factorsHtml = factors.slice(0, 3).map(f =>
                `<span class="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-gray-700 text-gray-300 mr-2 mb-2">${escapeHtml(f.factor)}</span>`
            ).join('') || '<span class="text-gray-500">No clear factors</span>';

            const tr = document.createElement('tr');
            tr.innerHTML = `
                <td class="py-4 px-4 whitespace-nowrap border-b border-gray-700">
                    <span class="text-xl font-bold text-gray-200">#${art.proposed_priority.rank}</span>
                    <span class="text-xs ml-2 text-gray-500 font-mono" title="Shift amount">
                        ${art.rank_shift > 0 ? '▲ +' + art.rank_shift : (art.rank_shift < 0 ? '▼ ' + Math.abs(art.rank_shift) : '=')}
                    </span>
                </td>
                <td class="py-4 px-4 whitespace-nowrap border-b border-gray-700 text-sm font-medium">
                    <button type="button" class="text-blue-400 hover:text-blue-300 text-left">${escapeHtml(art.file_path)}</button>
                </td>
                <td class="py-4 px-4 whitespace-nowrap border-b border-gray-700">
                    <span class="px-3 py-1 inline-flex text-xs leading-5 font-semibold rounded-full ${riskColor}">${escapeHtml(art.risk_level)}</span>
                </td>
                <td class="py-4 px-4 whitespace-nowrap border-b border-gray-700 font-mono text-sm text-gray-300">${(art.proposed_priority.score || 0).toFixed(4)}</td>
                <td class="py-4 px-4 border-b border-gray-700">
                    <div class="flex flex-wrap">${factorsHtml}</div>
                    <button type="button" class="mt-2 text-xs text-blue-300 hover:text-blue-200 view-detail-btn">View details</button>
                </td>
            `;

            const detailTrigger = tr.querySelector('button');
            const detailButton = tr.querySelector('.view-detail-btn');
            detailTrigger.addEventListener('click', () => openArtifactDetail(art));
            detailButton.addEventListener('click', () => openArtifactDetail(art));
            tableBody.appendChild(tr);
        });

        renderChart(result);
    }

    compareAnalysesBtn.addEventListener('click', () => {
        const firstId = comparisonA.value;
        const secondId = comparisonB.value;
        if (!firstId || !secondId) {
            comparisonResult.innerHTML = '<div class="text-red-400">Select two analyses to compare.</div>';
            return;
        }

        const first = historyJobs.find(job => job.job_id === firstId);
        const second = historyJobs.find(job => job.job_id === secondId);
        if (!first || !second || !first.result || !second.result) {
            comparisonResult.innerHTML = '<div class="text-red-400">Comparisons need completed analyses with results.</div>';
            return;
        }

        const normalizeRepoUrl = value => String(value || '').trim().replace(/\/+$/, '').replace(/\.git$/i, '').toLowerCase();
        if (normalizeRepoUrl(first.result.repo_url || first.config?.repo_url) !== normalizeRepoUrl(second.result.repo_url || second.config?.repo_url)) {
            comparisonResult.innerHTML = '<div class="text-red-400">Comparison is only supported for the same repository.</div>';
            return;
        }
        if (firstId === secondId) {
            comparisonResult.innerHTML = '<div class="text-yellow-400">Select two different analyses to compare.</div>';
            return;
        }

        const firstMap = new Map((first.result.artifacts || []).map(a => [a.file_path, a]));
        const secondMap = new Map((second.result.artifacts || []).map(a => [a.file_path, a]));
        const paths = Array.from(new Set([...firstMap.keys(), ...secondMap.keys()]));
        const sameCommit = first.result.commit_sha === second.result.commit_sha;
        const sameWeights = JSON.stringify(first.config?.weights || {}) === JSON.stringify(second.config?.weights || {});
        const sameBranch = (first.config?.branch || 'main') === (second.config?.branch || 'main');
        const differences = [];
        if (!sameCommit) differences.push('different commits');
        if (!sameWeights) differences.push('different scoring weights');
        if (!sameBranch) differences.push('different branches');
        const cause = differences.length
            ? differences.join(' and ')
            : 'same commit, branch, and weights (any result difference may come from analysis variability)';

        const rows = paths.map(filePath => {
            const a = firstMap.get(filePath);
            const b = secondMap.get(filePath);
            const aScore = a ? a.proposed_priority.score : 0;
            const bScore = b ? b.proposed_priority.score : 0;
            const aRank = a ? a.proposed_priority.rank : null;
            const bRank = b ? b.proposed_priority.rank : null;
            const delta = aRank !== null && bRank !== null ? aRank - bRank : null;
            const presence = a && b ? 'Present in both' : (a ? 'Removed in second' : 'Added in second');
            const shift = delta === null
                ? '—'
                : delta > 0 ? '▲ ' + delta : delta < 0 ? '▼ ' + Math.abs(delta) : '= unchanged';
            return `
                <tr class="border-b border-gray-700">
                    <td class="py-2 px-3">${escapeHtml(filePath)}</td>
                    <td class="py-2 px-3">${presence}</td>
                    <td class="py-2 px-3">${aRank ?? '—'}</td>
                    <td class="py-2 px-3">${bRank ?? '—'}</td>
                    <td class="py-2 px-3">${shift}</td>
                    <td class="py-2 px-3">${Number(aScore).toFixed(3)} → ${Number(bScore).toFixed(3)}</td>
                </tr>
            `;
        }).join('');

        comparisonResult.innerHTML = `
            <div class="mb-3 text-gray-200">
                Likely cause: <span class="font-semibold text-emerald-300">${cause}</span>
            </div>
            <div class="overflow-x-auto">
                <table class="w-full text-left text-sm">
                    <thead class="bg-gray-900/60">
                        <tr>
                            <th class="py-2 px-3">File</th>
                            <th class="py-2 px-3">Change</th>
                            <th class="py-2 px-3">First rank</th>
                            <th class="py-2 px-3">Second rank</th>
                            <th class="py-2 px-3">Shift</th>
                            <th class="py-2 px-3">Score delta</th>
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        `;
    });

    async function triggerDownload(response, fallbackName) {
        const disposition = response.headers.get('Content-Disposition') || '';
        const match = /filename\s*=\s*"?([^";]+)"?/i.exec(disposition);
        const filename = match ? decodeURIComponent(match[1]) : fallbackName;
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = filename;
        link.style.display = 'none';
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        URL.revokeObjectURL(url);
        return filename;
    }

    exportCsvBtn.disabled = true;
    exportCsvBtn.classList.add('opacity-50', 'cursor-not-allowed');
    exportPdfBtn.disabled = true;
    exportPdfBtn.classList.add('opacity-50', 'cursor-not-allowed');

    exportCsvBtn.addEventListener('click', async () => {
        if (!currentJobId || exportCsvBtn.disabled || exportCsvBtn.dataset.exporting === 'true') return;

        exportCsvBtn.dataset.exporting = 'true';
        exportCsvBtn.disabled = true;
        exportCsvBtn.classList.add('opacity-50', 'cursor-not-allowed');
        exportCsvBtn.innerHTML = `
            <svg class="w-4 h-4 mr-2 animate-spin" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 12a8 8 0 0116 0" />
            </svg>
            Exporting...
        `;

        try {
            const response = await fetch(`/api/jobs/${currentJobId}/export`);
            if (!response.ok) {
                const payload = await response.json().catch(() => ({}));
                const message = payload.detail && typeof payload.detail === 'object'
                    ? payload.detail.message || payload.detail.error || 'Unable to export CSV.'
                    : (payload.detail || 'Unable to export CSV.');
                throw new Error(message);
            }

            const repoName = (lastResult && lastResult.repo_url ? lastResult.repo_url.split('/').filter(Boolean).pop() : 'repository').replace(/[^a-zA-Z0-9._-]+/g, '_');
            await triggerDownload(response, `technical_debt_analysis_${repoName}_${new Date().toISOString().slice(0, 10)}.csv`);
        } catch (error) {
            console.error('CSV download failed:', error);
            statusSection.classList.remove('hidden');
            statusText.innerText = `Export failed: ${error.message}`;
            statusText.className = 'text-red-400 mt-1 font-semibold';
        } finally {
            exportCsvBtn.dataset.exporting = 'false';
            exportCsvBtn.disabled = !currentJobId || !(lastResult && lastResult.artifacts && lastResult.artifacts.length > 0);
            exportCsvBtn.classList.toggle('opacity-50', exportCsvBtn.disabled);
            exportCsvBtn.classList.toggle('cursor-not-allowed', exportCsvBtn.disabled);
            exportCsvBtn.innerHTML = defaultExportLabel;
        }
    });

    exportPdfBtn.addEventListener('click', async () => {
        if (!currentJobId || exportPdfBtn.disabled || exportPdfBtn.dataset.exporting === 'true') return;

        exportPdfBtn.dataset.exporting = 'true';
        exportPdfBtn.disabled = true;
        exportPdfBtn.classList.add('opacity-50', 'cursor-not-allowed');
        exportPdfBtn.innerHTML = `
            <svg class="w-4 h-4 mr-2 animate-spin" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 12a8 8 0 0116 0" />
            </svg>
            Exporting...
        `;

        try {
            const response = await fetch(`/api/jobs/${currentJobId}/export/pdf`);
            if (!response.ok) {
                const payload = await response.json().catch(() => ({}));
                const message = payload.detail && typeof payload.detail === 'object'
                    ? payload.detail.message || payload.detail.error || 'Unable to export PDF.'
                    : (payload.detail || 'Unable to export PDF.');
                throw new Error(message);
            }

            const repoName = (lastResult && lastResult.repo_url ? lastResult.repo_url.split('/').filter(Boolean).pop() : 'repository').replace(/[^a-zA-Z0-9._-]+/g, '_');
            await triggerDownload(response, `technical_debt_report_${repoName}_${new Date().toISOString().slice(0, 10)}.pdf`);
        } catch (error) {
            console.error('PDF download failed:', error);
            statusSection.classList.remove('hidden');
            statusText.innerText = `Export failed: ${error.message}`;
            statusText.className = 'text-red-400 mt-1 font-semibold';
        } finally {
            exportPdfBtn.dataset.exporting = 'false';
            exportPdfBtn.disabled = !currentJobId || !(lastResult && lastResult.artifacts && lastResult.artifacts.length > 0);
            exportPdfBtn.classList.toggle('opacity-50', exportPdfBtn.disabled);
            exportPdfBtn.classList.toggle('cursor-not-allowed', exportPdfBtn.disabled);
            exportPdfBtn.innerHTML = defaultPdfExportLabel;
        }
    });

    applyWeightsBtn.addEventListener('click', async () => {
        if (!currentJobId || !currentJobReady) {
            statusSection.classList.remove('hidden');
            statusText.innerText = 'Select or run an analysis before applying weights.';
            statusText.className = 'text-yellow-400 mt-1 font-semibold';
            return;
        }

        const payload = {
            proposed_static: Number(weightStatic.value),
            proposed_repo: Number(weightRepo.value),
            proposed_llm: Number(weightSemantic.value),
        };
        const requestJobId = currentJobId;

        setWeightControlsDisabled(true);
        analyzeBtn.disabled = true;
        analyzeBtn.classList.add('opacity-50', 'cursor-not-allowed');
        statusText.innerText = 'Recalculating ranking with the selected weights...';
        statusText.className = 'text-blue-400 mt-1 font-semibold';
        try {
            const response = await fetch(`/api/jobs/${requestJobId}/weights`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            const data = await response.json();
            if (!response.ok) throw new Error(data.detail?.message || 'Unable to apply weights.');
            if (currentJobId === requestJobId) {
                lastResult = data.result;
                renderResults(data.result);
                updateWeightInputsFromJob({ config: { weights: data.weights } });
                statusText.innerText = 'Weights applied successfully.';
                statusText.className = 'text-emerald-400 mt-1 font-semibold';
            }
            await loadHistory();
        } catch (error) {
            statusSection.classList.remove('hidden');
            statusText.innerText = error.message;
            statusText.className = 'text-red-400 mt-1 font-semibold';
        } finally {
            setWeightControlsDisabled(!currentJobReady);
            analyzeBtn.disabled = false;
            analyzeBtn.classList.remove('opacity-50', 'cursor-not-allowed');
        }
    });

    resetWeightsBtn.addEventListener('click', async () => {
        if (!currentJobId || !currentJobReady) {
            statusSection.classList.remove('hidden');
            statusText.innerText = 'Select or run an analysis before resetting weights.';
            statusText.className = 'text-yellow-400 mt-1 font-semibold';
            return;
        }

        const requestJobId = currentJobId;
        setWeightControlsDisabled(true);
        analyzeBtn.disabled = true;
        analyzeBtn.classList.add('opacity-50', 'cursor-not-allowed');
        statusText.innerText = 'Restoring default scoring weights...';
        statusText.className = 'text-blue-400 mt-1 font-semibold';
        try {
            const response = await fetch(`/api/jobs/${requestJobId}/weights/reset`, { method: 'POST' });
            const data = await response.json();
            if (!response.ok) throw new Error(data.detail?.message || 'Unable to reset weights.');
            if (currentJobId === requestJobId) {
                lastResult = data.result;
                renderResults(data.result);
                updateWeightInputsFromJob({ config: { weights: data.weights } });
                statusText.innerText = 'Weights reset to default values.';
                statusText.className = 'text-emerald-400 mt-1 font-semibold';
            }
            await loadHistory();
        } catch (error) {
            statusSection.classList.remove('hidden');
            statusText.innerText = error.message;
            statusText.className = 'text-red-400 mt-1 font-semibold';
        } finally {
            setWeightControlsDisabled(!currentJobReady);
            analyzeBtn.disabled = false;
            analyzeBtn.classList.remove('opacity-50', 'cursor-not-allowed');
        }
    });

    rankingSearch.addEventListener('input', () => {
        if (lastResult) renderResults(lastResult);
    });

    riskFilter.addEventListener('change', () => {
        if (lastResult) renderResults(lastResult);
    });

    sortOrder.addEventListener('change', () => {
        if (lastResult) renderResults(lastResult);
    });

    tabRanking.addEventListener('click', () => {
        tabRanking.className = 'border-blue-500 text-blue-400 whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors';
        tabShifts.className = 'border-transparent text-gray-400 hover:text-gray-300 hover:border-gray-300 whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors';
        tableContainer.classList.remove('hidden');
        chartContainer.classList.add('hidden');
    });

    tabShifts.addEventListener('click', () => {
        tabShifts.className = 'border-blue-500 text-blue-400 whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors';
        tabRanking.className = 'border-transparent text-gray-400 hover:text-gray-300 hover:border-gray-300 whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors';
        chartContainer.classList.remove('hidden');
        tableContainer.classList.add('hidden');
    });

    form.addEventListener('submit', async (e) => {
        e.preventDefault();

        const urls = Array.from(new Set(
            document.getElementById('repoUrls').value
                .split(/\r?\n/)
                .map(value => value.trim())
                .filter(Boolean)
        ));
        const invalidUrls = urls.filter(url => !isValidRepositoryUrl(url));
        if (!urls.length) {
            statusSection.classList.remove('hidden');
            statusText.innerText = 'Enter at least one repository URL.';
            statusText.className = 'text-red-400 mt-1 font-semibold';
            return;
        }
        if (urls.length > 10) {
            statusSection.classList.remove('hidden');
            statusText.innerText = `This batch has ${urls.length} URLs. The maximum is 10; remove ${urls.length - 10} URL(s) and try again.`;
            statusText.className = 'text-red-400 mt-1 font-semibold';
            return;
        }
        if (invalidUrls.length) {
            statusSection.classList.remove('hidden');
            statusText.innerText = `These entries are not valid repository URLs: ${invalidUrls.join(', ')}`;
            statusText.className = 'text-red-400 mt-1 font-semibold';
            return;
        }

        if (pollInterval) clearInterval(pollInterval);
        pollInterval = null;
        currentJobId = null;
        currentJobReady = false;
        lastResult = null;
        batchJobs = urls.map(repoUrl => ({
            repoUrl,
            job_id: null,
            status: 'submitting',
            progress: 'Submitting analysis...',
            result: null,
            config: null,
        }));
        setExportButtonsDisabled(true);
        setWeightControlsDisabled(true);
        const branch = document.getElementById('branch').value;

        resultsSection.classList.add('hidden');
        statusSection.classList.remove('hidden');
        setWeightControlsDisabled(true);
        analyzeBtn.disabled = true;
        analyzeBtn.classList.add('opacity-50', 'cursor-not-allowed');

        statusText.innerText = `Submitting ${urls.length} ${urls.length === 1 ? 'analysis' : 'analyses'}...`;
        statusText.className = 'text-blue-400 mt-1 font-semibold';
        loader.classList.remove('hidden');
        renderBatchStatus();

        for (const job of batchJobs) {
            try {
                const response = await fetch('/api/jobs', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ repo_url: job.repoUrl, branch, shallow_clone: true }),
                });
                const payload = await response.json().catch(() => ({}));
                if (!response.ok) {
                    const detail = payload.detail;
                    throw new Error(typeof detail === 'string' ? detail : (detail?.message || 'Failed to submit analysis.'));
                }
                job.job_id = payload.job_id;
                job.status = payload.status || 'pending';
                job.progress = payload.progress || 'Analysis submitted.';
            } catch (error) {
                job.status = 'failed';
                job.progress = `Submission failed: ${error.message}`;
            }
            renderBatchStatus();
        }

        if (batchJobs.some(job => job.job_id)) {
            pollInterval = setInterval(pollBatch, 2000);
            pollBatch();
        } else {
            finishBatch();
        }
    });

    setWeightControlsDisabled(!currentJobReady);
    loadHistory();
});
