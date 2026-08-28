// API Configuration
const API_BASE_URL = window.location.origin;

const queryInput = document.getElementById('queryInput');
const analyzeBtn = document.getElementById('analyzeBtn');
const clearBtn = document.getElementById('clearBtn');
const resultsSection = document.getElementById('resultsSection');
const resultsContent = document.getElementById('resultsContent');
const emptyState = document.getElementById('emptyState');
const agentChips = document.getElementById('agentChips');
const sqlChips = document.getElementById('sqlChips');
const tabAgents = document.getElementById('tabAgents');
const tabSql = document.getElementById('tabSql');

let isAnalyzing = false;
let currentMode = 'agents';
let ndjsonBuffer = '';

function setMode(mode) {
    currentMode = mode;
    tabAgents.classList.toggle('is-active', mode === 'agents');
    tabSql.classList.toggle('is-active', mode === 'sql');
    agentChips.style.display = mode === 'agents' ? 'flex' : 'none';
    sqlChips.style.display = mode === 'sql' ? 'flex' : 'none';
    queryInput.placeholder = mode === 'sql'
        ? "Ask the warehouse, e.g. 'Which region generated the highest completed revenue?'"
        : "What would you like to analyze? For example: 'Analyze revenue trends for Q1 and Q2'";
}

tabAgents.addEventListener('click', () => setMode('agents'));
tabSql.addEventListener('click', () => setMode('sql'));

analyzeBtn.addEventListener('click', handleAnalyze);
clearBtn.addEventListener('click', handleClear);
queryInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.ctrlKey) {
        handleAnalyze();
    }
});

document.querySelectorAll('.example-chip').forEach(chip => {
    chip.addEventListener('click', () => {
        queryInput.value = chip.getAttribute('data-query');
        queryInput.focus();
    });
});

async function handleAnalyze() {
    const query = queryInput.value.trim();
    if (!query) {
        showError('Please enter a question or request');
        return;
    }
    if (isAnalyzing) {
        return;
    }

    setAnalyzing(true);
    hideEmptyState();
    clearResults();

    try {
        if (currentMode === 'sql') {
            await runSql(query);
        } else {
            await runAgents(query);
        }
    } catch (error) {
        console.error('Error:', error);
        showError(`Failed to analyze: ${error.message}`);
    } finally {
        setAnalyzing(false);
    }
}

async function runAgents(query) {
    ndjsonBuffer = '';
    const response = await fetch(`${API_BASE_URL}/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            query,
            max_iterations: 10,
            message_window: 8
        })
    });

    if (!response.ok) {
        let detail = `Server error: ${response.status}`;
        try {
            const body = await response.json();
            if (body.detail) {
                detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
            }
        } catch (_) { /* ignore */ }
        throw new Error(detail);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        ndjsonBuffer += decoder.decode(value, { stream: true });
        const lines = ndjsonBuffer.split('\n');
        ndjsonBuffer = lines.pop() || '';
        for (const line of lines) {
            if (!line.trim()) continue;
            try {
                displayEvent(JSON.parse(line));
            } catch (e) {
                console.error('Failed to parse event:', e);
            }
        }
    }
    if (ndjsonBuffer.trim()) {
        try {
            displayEvent(JSON.parse(ndjsonBuffer));
        } catch (_) { /* incomplete tail */ }
    }
}

async function runSql(question) {
    const response = await fetch(`${API_BASE_URL}/analyze-sql`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question })
    });
    if (!response.ok) {
        let detail = `Server error: ${response.status}`;
        try {
            const body = await response.json();
            if (body.detail) {
                detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
            }
        } catch (_) { /* ignore */ }
        throw new Error(detail);
    }
    displaySqlResult(await response.json());
}

function displaySqlResult(data) {
    hideEmptyState();
    resultsSection.style.display = 'block';
    const insight = data.insight || 'No insight returned';
    const sql = data.sql || '';
    const columns = (data.result && data.result.columns) || [];
    const rows = (data.result && data.result.rows) || [];
    let table = '';
    if (columns.length) {
        table = '<table class="sql-table"><thead><tr>' +
            columns.map(c => `<th>${escapeHtml(String(c))}</th>`).join('') +
            '</tr></thead><tbody>' +
            rows.slice(0, 25).map(row =>
                '<tr>' + row.map(cell => `<td>${escapeHtml(String(cell))}</td>`).join('') + '</tr>'
            ).join('') +
            '</tbody></table>';
    }
    resultsContent.innerHTML = `
        <div class="result-item finish">
            <div class="result-header"><span class="result-type">${escapeHtml(data.status || 'done')}</span></div>
            <div class="result-content">${escapeHtml(insight)}</div>
        </div>
        ${sql ? `<div class="result-item"><div class="result-header"><span class="result-type">SQL</span></div><pre class="sql-meta">${escapeHtml(sql)}</pre></div>` : ''}
        ${table ? `<div class="result-item"><div class="result-header"><span class="result-type">Rows</span></div>${table}</div>` : ''}
    `;
}

function displayEvent(event) {
    const { type, agent, decision, reasoning, output, error, data } = event;

    let itemClass = 'result-item';
    let typeLabel = 'Event';
    let content = '';

    switch (type) {
        case 'start':
            itemClass += ' decision';
            typeLabel = 'Started';
            content = data || 'Analysis started';
            break;
        case 'decision':
            itemClass += ' decision';
            typeLabel = 'Decision';
            content = `Routing to: ${decision || 'Unknown'}`;
            if (reasoning) content += `\n\nReasoning: ${reasoning}`;
            break;
        case 'action':
            itemClass += ' action';
            typeLabel = agent || 'Action';
            content = output || 'Processing...';
            break;
        case 'finish':
            itemClass += ' finish';
            typeLabel = 'Complete';
            content = data || 'Analysis completed successfully';
            break;
        case 'error':
            itemClass += ' error';
            typeLabel = 'Error';
            content = error || 'An error occurred';
            break;
        default:
            content = JSON.stringify(event, null, 2);
    }

    const item = document.createElement('div');
    item.className = itemClass;
    item.innerHTML = `
        <div class="result-header">
            <span class="result-type">${escapeHtml(typeLabel)}</span>
        </div>
        <div class="result-content">${escapeHtml(content)}</div>
    `;
    resultsContent.appendChild(item);
    resultsSection.style.display = 'block';

    if (type === 'action' && agent === 'Business_Strategist' && output) {
        const strategy = parseStrategy(output);
        if (strategy && strategy.actions) {
            renderStrategy(strategy, item);
        }
    }
    resultsContent.scrollTop = resultsContent.scrollHeight;
}

function parseStrategy(output) {
    if (!output.includes('STRATEGY:')) return null;
    try {
        let jsonStr = output.substring(output.indexOf('STRATEGY:') + 'STRATEGY:'.length).trim();
        jsonStr = jsonStr.replace(/^```json\s*/, '').replace(/^```\s*/, '').replace(/\s*```$/, '');
        let prev = '';
        while (jsonStr !== prev) {
            prev = jsonStr;
            jsonStr = jsonStr.replace(/\{\{/g, '{').replace(/\}\}/g, '}');
        }
        return JSON.parse(jsonStr.trim());
    } catch (e) {
        return null;
    }
}

function setAnalyzing(analyzing) {
    isAnalyzing = analyzing;
    analyzeBtn.disabled = analyzing;
    const buttonText = analyzeBtn.querySelector('.button-text');
    const buttonLoader = analyzeBtn.querySelector('.button-loader');
    if (analyzing) {
        buttonText.style.display = 'none';
        buttonLoader.style.display = 'flex';
    } else {
        buttonText.style.display = 'inline';
        buttonLoader.style.display = 'none';
    }
}

function clearResults() {
    resultsContent.innerHTML = '';
    resultsSection.style.display = 'none';
}

function hideEmptyState() {
    emptyState.style.display = 'none';
}

function showEmptyState() {
    emptyState.style.display = 'block';
}

function handleClear() {
    clearResults();
    queryInput.value = '';
    queryInput.focus();
    showEmptyState();
}

function showError(message) {
    displayEvent({ type: 'error', error: message });
    setAnalyzing(false);
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

function renderStrategy(strategy, parentItem) {
    const contentDiv = parentItem.querySelector('.result-content');
    if (!contentDiv) return;
    const sortedActions = [...strategy.actions].sort((a, b) => (b.rating || 0) - (a.rating || 0));
    let html = '';
    if (strategy.summary) {
        html += `<div class="strategy-summary"><strong>Strategic Insight:</strong> ${escapeHtml(strategy.summary)}</div>`;
    }
    html += '<div class="strategy-actions">';
    sortedActions.forEach((action, index) => {
        const rating = action.rating || 0;
        html += `<div class="strategy-action">
            <div><strong>Action ${index + 1}:</strong> ${escapeHtml(action.action)}</div>
            ${action.rationale ? `<div>${escapeHtml(action.rationale)}</div>` : ''}
            <div>Priority ${rating}/10</div>
        </div>`;
    });
    html += '</div>';
    contentDiv.innerHTML = html;
}

queryInput.addEventListener('input', function () {
    this.style.height = 'auto';
    this.style.height = this.scrollHeight + 'px';
});
