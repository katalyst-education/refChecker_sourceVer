import { test, expect } from '@playwright/test';
import { choosePaperFile, openRecentCheck, recentCheckRow, recentChecks, showRecentChecks } from './helpers.js';

async function setupWebSocketMock(page) {
  await page.addInitScript(() => {
    const connections = {};

    class MockWebSocket {
      constructor(url, protocols) {
        // Only the app's /api/ws/ socket is mocked. Vite's HMR client (and any
        // other socket) must use the real WebSocket — replacing the global
        // outright breaks HMR and floods the page with errors, hanging the test.
        if (typeof url !== 'string' || url.indexOf('/api/ws/') === -1) {
          return new __RealWebSocket(url, protocols);
        }
        this.url = url;
        this.sessionId = url.split('/').pop();
        this.readyState = 1; // OPEN
        connections[this.sessionId] = this;
        setTimeout(() => {
          this.onopen?.({});
        }, 0);
      }

      send() {}

      close() {
        this.readyState = 3; // CLOSED
        delete connections[this.sessionId];
        this.onclose?.({ code: 1000, reason: 'mock-close' });
      }

      _emit(data) {
        this.onmessage?.({ data: JSON.stringify(data) });
      }
    }

    window.__wsConnections = connections;
    const __RealWebSocket = window.WebSocket;
    window.WebSocket = MockWebSocket;
  });

  const emit = async (sessionId, payload) => {
    await page.waitForFunction((id) => !!window.__wsConnections?.[id], sessionId);
    await page.evaluate(([id, data]) => {
      window.__wsConnections[id]?._emit(data);
    }, [sessionId, payload]);
  };

  return { emit };
}

async function setupApiMock(page, serverState) {
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;

    const json = (status, body) => route.fulfill({
      status,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });

    if (path === '/api/auth/providers') return json(200, { providers: [] });
    if (path === '/api/auth/me') return json(401, { detail: 'Not authenticated' });
    if (path === '/api/llm-configs') return json(200, []);
    if (path === '/api/settings/semantic-scholar') return json(200, { enabled: false });
    if (path === '/api/health') return json(200, { status: 'ok' });
    if (/^\/api\/check\/\d+\/retractions$/.test(path)) return json(200, { pending: 0, results: [] });

    if (path === '/api/check' && route.request().method() === 'POST') {
      const next = serverState.startQueue.shift();
      if (!next) return json(500, { detail: 'No mock start response available' });

      const historyEntry = {
        id: next.checkId,
        paper_title: next.paperTitle,
        paper_source: next.paperSource,
        timestamp: new Date().toISOString(),
        total_refs: next.totalRefs,
        errors_count: next.stats?.errors_count ?? 0,
        warnings_count: next.stats?.warnings_count ?? 0,
        suggestions_count: next.stats?.suggestions_count ?? 0,
        unverified_count: next.stats?.unverified_count ?? 0,
        refs_with_errors: next.stats?.refs_with_errors ?? 0,
        refs_with_warnings_only: next.stats?.refs_with_warnings_only ?? 0,
        refs_verified: next.stats?.refs_verified ?? 0,
        status: 'in_progress',
        session_id: next.sessionId,
      };

      serverState.history = [historyEntry, ...serverState.history.filter((h) => h.id !== historyEntry.id)];
      serverState.details[next.checkId] = {
        ...historyEntry,
        results: next.results || [],
      };

      return json(200, {
        session_id: next.sessionId,
        check_id: next.checkId,
        message: 'Check started',
        source: next.paperSource,
      });
    }

    if (path === '/api/history') {
      return json(200, serverState.history);
    }

    if (path.startsWith('/api/history/')) {
      const id = Number(path.split('/').pop());
      const detail = serverState.details[id];
      if (!detail) return json(404, { detail: 'Not found' });
      return json(200, detail);
    }

    if (path.startsWith('/api/cancel/')) {
      return json(200, { message: 'Cancelled' });
    }

    return json(404, { detail: 'Unhandled mock path', path });
  });
}

test.describe('SourceVerifier Web UI', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/');
  });

  test('should load the homepage', async ({ page }) => {
    await expect(page.locator('h1')).toContainText('SourceVerifier');
    // Check main panel is visible
    await expect(page.getByRole('heading', { name: 'Check a document' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Check a document' })).toBeVisible();
  });

  test('should show file upload by default and no URL field', async ({ page }) => {
    await expect(page.getByRole('tab', { name: 'Upload file' })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByText(/Drag files here/i)).toBeVisible();
    await expect(page.getByRole('button', { name: 'URL / ArXiv ID' })).toHaveCount(0);
    await expect(page.getByRole('tab', { name: /URL|ArXiv/i })).toHaveCount(0);
    await expect(page.getByPlaceholder(/Enter ArXiv ID/i)).toHaveCount(0);
  });

  test('should switch to file upload mode', async ({ page }) => {
    // Upload is the default tab: leave it first, so the click really switches.
    await page.getByRole('tab', { name: 'Paste text' }).click();
    await expect(page.getByText(/Drag files here/i)).toHaveCount(0);

    const fileButton = page.getByRole('tab', { name: 'Upload file' });
    await fileButton.click();

    await expect(fileButton).toBeVisible();
    await expect(fileButton).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByText(/Drag files here/i)).toBeVisible();
  });

  test('should disable submit button when no file is chosen', async ({ page }) => {
    const submitButton = page.getByRole('button', { name: 'Check References' });
    // Button should be disabled when no file is chosen
    await expect(submitButton).toBeDisabled();
  });

  test('should submit an uploaded file and show processing state', async ({ page }) => {
    // Mock the whole backend, as the other check tests do. Answering only
    // POST /api/check let the real test backend report that check 42 does not
    // exist, which reset the page before the Cancel button could be seen.
    await setupApiMock(page, {
      startQueue: [{ sessionId: 'test-session-123', checkId: 42, paperTitle: 'attention.txt', paperSource: 'attention.txt', totalRefs: 0 }],
      history: [],
      details: {},
    });
    await setupWebSocketMock(page);
    await page.goto('/');

    // Choose a file
    await choosePaperFile(page, 'attention.txt');

    // Submit form
    const submitButton = page.getByRole('button', { name: 'Check References' });
    await submitButton.click();

    // Should show cancel button (indicating checking state)
    await expect(page.getByRole('main').getByRole('button', { name: 'Cancel', exact: true })).toBeVisible();
  });

  test('isolates concurrent sessions, history clicks, and per-paper references', async ({ page }) => {
    const serverState = {
      startQueue: [
        {
          sessionId: 'sess-one',
          checkId: 201,
          paperTitle: 'Paper One',
          paperSource: 'paper-one.pdf',
          totalRefs: 2,
          stats: { errors_count: 0, warnings_count: 1, unverified_count: 0 },
          results: [
            { index: 1, title: 'Paper One Ref A', status: 'verified', errors: [], warnings: [], authoritative_urls: [] },
            { index: 2, title: 'Paper One Ref B', status: 'warning', errors: [], warnings: [{ warning_type: 'note', warning_details: 'Minor discrepancy' }], authoritative_urls: [] },
          ],
        },
        {
          sessionId: 'sess-two',
          checkId: 202,
          paperTitle: 'Paper Two',
          paperSource: 'paper-two.pdf',
          totalRefs: 1,
          stats: { errors_count: 1, warnings_count: 0, unverified_count: 0 },
          results: [
            { index: 1, title: 'Paper Two Ref A', status: 'error', errors: [{ error_type: 'title', error_details: 'Mismatch' }], warnings: [], authoritative_urls: [] },
          ],
        },
      ],
      history: [
        {
          id: 301,
          paper_title: 'Historical Paper',
          paper_source: 'history.pdf',
          timestamp: '2024-05-01T12:00:00Z',
          total_refs: 3,
          errors_count: 1,
          warnings_count: 1,
          unverified_count: 1,
          status: 'completed',
          results: [
            { index: 1, title: 'Historical Ref A', status: 'verified', errors: [], warnings: [], authoritative_urls: [] },
            { index: 2, title: 'Historical Ref B', status: 'warning', errors: [], warnings: [{ warning_type: 'note', warning_details: 'Minor' }], authoritative_urls: [] },
            { index: 3, title: 'Historical Ref C', status: 'unverified', errors: [], warnings: [], authoritative_urls: [] },
          ],
        },
      ],
      details: {},
    };
    serverState.details[301] = serverState.history[0];

    await setupApiMock(page, serverState);
    await setupWebSocketMock(page);

    await page.goto('/');

    // Start first check
    const progress = /Checking, \d+ of \d+|Finding references/;

    await choosePaperFile(page, 'paper-one.txt');
    await page.getByRole('button', { name: 'Check References' }).click();

    // Recent checks (on the start page) replaced the history sidebar.
    await showRecentChecks(page);
    await expect(recentChecks(page).getByRole('button', { name: 'Paper One', exact: true })).toBeVisible();
    // During in-progress, the row shows "Checking, X of Y" or "Finding references…"
    await expect(recentCheckRow(page, 'Paper One').getByText(progress)).toBeVisible({ timeout: 10000 });

    // Start second check while first is in progress (the start page holds the input card)
    await choosePaperFile(page, 'paper-two.txt');
    await page.getByRole('button', { name: 'Check References' }).click();

    await showRecentChecks(page);
    await expect(recentChecks(page).getByRole('button', { name: 'Paper Two', exact: true })).toBeVisible();
    // Second check also shows similar progress format
    await expect(recentCheckRow(page, 'Paper Two').getByText(progress)).toBeVisible({ timeout: 10000 });

    // Switch to Paper Two and confirm its data
    await openRecentCheck(page, 'Paper Two');
    await expect(page.getByText('References (1)')).toBeVisible();
    await expect(page.getByText('Paper Two Ref A', { exact: true })).toBeVisible();
    await expect(page.getByText('Paper One Ref B', { exact: true })).not.toBeVisible({ timeout: 1000 });

    // Switch to Paper One and confirm its data is intact
    await showRecentChecks(page);
    await openRecentCheck(page, 'Paper One');
    await expect(page.getByText('References (2)')).toBeVisible();
    await expect(page.getByText('Paper One Ref A', { exact: true })).toBeVisible();
    await expect(page.getByText('Paper Two Ref A', { exact: true })).not.toBeVisible({ timeout: 1000 });

    // Switch to historical completed run and ensure correct results render
    await showRecentChecks(page);
    await openRecentCheck(page, 'Historical Paper');
    await expect(page.getByText('References (3)')).toBeVisible();
    await expect(page.getByText('Historical Ref A', { exact: true })).toBeVisible();
  });

  test('should display history sidebar', async ({ page }) => {
    // The history now lives in "Recent checks" on the start page.
    await expect(recentChecks(page).getByRole('heading', { name: 'Recent checks' })).toBeVisible();
  });

  test('citation health sits to the right of the reference counts', async ({ page }) => {
    const check = {
      id: 999,
      paper_title: 'Height Test Paper',
      paper_source: 'height-test.pdf',
      status: 'completed',
      timestamp: '2026-01-01T10:00:00Z',
      total_refs: 3,
      processed_refs: 3,
      results: [
        { index: 1, title: 'Ref A', status: 'verified', errors: [], warnings: [] },
        { index: 2, title: 'Ref B', status: 'warning', errors: [], warnings: [{ warning_type: 'year', warning_details: 'Year mismatch' }] },
        { index: 3, title: 'Ref C', status: 'error', errors: [{ error_type: 'title', error_details: 'Title mismatch' }], warnings: [] },
      ],
    };

    await setupApiMock(page, { history: [check], details: { [check.id]: check } });
    await page.goto('/');
    await openRecentCheck(page, check.paper_title);

    const counts = page.getByRole('region', { name: 'Reference counts' });
    const total = counts.getByText('of 3', { exact: true });
    const health = counts.getByText('Citation health', { exact: true });
    await expect(total).toBeVisible();
    await expect(health).toBeVisible();
    await expect(counts.getByText('Summary', { exact: true })).toHaveCount(0);

    const totalBounds = await total.boundingBox();
    const healthBounds = await health.boundingBox();
    expect(healthBounds.x).toBeGreaterThan(totalBounds.x + totalBounds.width);
    expect(healthBounds.y).toBeLessThan(totalBounds.y + totalBounds.height);
    expect(healthBounds.y + healthBounds.height).toBeGreaterThan(totalBounds.y);

    const { height } = await counts.boundingBox();
    await counts.getByTitle('1 reference with a warning only', { exact: true }).click();
    const clearFilters = counts.getByTitle('Clear all active filters');
    await expect(clearFilters).toHaveText('Filtered: warning');
    expect(Math.abs((await counts.boundingBox()).height - height)).toBeLessThanOrEqual(2);
    await clearFilters.click();
    await expect(clearFilters).toHaveCount(0);
  });

  test('paper-level counts are correct and suggestions display properly', async ({ page }) => {
    // Set up a check with specific issue counts to validate
    const serverState = {
      startQueue: [
        {
          sessionId: 'sess-counts-test',
          checkId: 1000,
          paperTitle: 'Counts Test Paper',
          paperSource: 'counts-test.pdf',
          totalRefs: 4,
          stats: { 
            errors_count: 1, 
            warnings_count: 2, 
            suggestions_count: 1,
            unverified_count: 0,
            refs_with_errors: 1,
            refs_with_warnings_only: 1,
            refs_verified: 2
          },
          results: [
            { index: 1, title: 'Verified Ref', status: 'verified', errors: [], warnings: [], suggestions: [], authoritative_urls: [] },
            { index: 2, title: 'Warning Only Ref', status: 'warning', errors: [], warnings: [{ warning_type: 'author', warning_details: 'Author mismatch' }], suggestions: [], authoritative_urls: [] },
            { index: 3, title: 'Error Ref', status: 'error', errors: [{ error_type: 'title', error_details: 'Title mismatch' }], warnings: [{ warning_type: 'year', warning_details: 'Year mismatch' }], suggestions: [], authoritative_urls: [] },
            { index: 4, title: 'Suggestion Ref', status: 'suggestion', errors: [], warnings: [], suggestions: [{ suggestion_type: 'url', suggestion_details: 'Reference could include arXiv URL: https://arxiv.org/abs/1234.5678' }], authoritative_urls: [] },
          ],
        },
      ],
      history: [],
      details: {},
    };

    await setupApiMock(page, serverState);
    const { emit } = await setupWebSocketMock(page);

    await page.goto('/');

    // Start check
    await choosePaperFile(page, 'counts-test.txt');
    await page.getByRole('button', { name: 'Check References' }).click();

    // Wait for check to start - use the Cancel button in main panel, not sidebar
    await expect(page.getByRole('main').getByRole('button', { name: 'Cancel' })).toBeVisible();

    // Emit WebSocket messages to simulate check completion
    const sessionId = 'sess-counts-test';

    const results = [
      { index: 1, title: 'Verified Ref', status: 'verified', errors: [], warnings: [], suggestions: [], authoritative_urls: [] },
      { index: 2, title: 'Warning Only Ref', status: 'warning', errors: [], warnings: [{ warning_type: 'author', warning_details: 'Author mismatch' }], suggestions: [], authoritative_urls: [] },
      { index: 3, title: 'Error Ref', status: 'error', errors: [{ error_type: 'title', error_details: 'Title mismatch' }], warnings: [{ warning_type: 'year', warning_details: 'Year mismatch' }], suggestions: [], authoritative_urls: [] },
      { index: 4, title: 'Suggestion Ref', status: 'suggestion', errors: [], warnings: [], suggestions: [{ suggestion_type: 'url', suggestion_details: 'Reference could include arXiv URL: https://arxiv.org/abs/1234.5678' }], authoritative_urls: [] },
    ];

    await emit(sessionId, {
      type: 'references_extracted',
      total_refs: 4,
      count: 4,
      references: results.map(({ index: _index, status: _status, errors: _errors, warnings: _warnings, suggestions: _suggestions, authoritative_urls: _authoritativeUrls, ...ref }) => ref),
    });

    // Emit summary_update with suggestions_count
    await emit(sessionId, {
      type: 'summary_update',
      total_refs: 4,
      processed_refs: 4,
      errors_count: 1,
      warnings_count: 2,
      suggestions_count: 1,
      unverified_count: 0,
      refs_with_errors: 1,
      refs_with_warnings_only: 1,
      refs_with_suggestions_only: 1,
      refs_verified: 2,
    });

    // Emit reference results using the real backend WebSocket payload shape.
    for (const ref of results) {
      await emit(sessionId, { type: 'reference_result', ...ref });
    }

    // Emit completion
    await emit(sessionId, {
      type: 'completed',
      total_refs: 4,
      processed_refs: 4,
      errors_count: 1,
      warnings_count: 2,
      suggestions_count: 1,
      unverified_count: 0,
      refs_with_errors: 1,
      refs_with_warnings_only: 1,
      refs_with_suggestions_only: 1,
      refs_verified: 2,
    });

    await expect(page.getByRole('region', { name: 'Reference counts' })).toBeVisible();
    
    // Verify the issue chips show correct counts. These chips count REFERENCES
    // per issue type (matching the References status row), NOT raw issue items —
    // so Ref 3 (which has an error AND a warning) is an error reference, leaving
    // exactly 1 warning-only reference (Ref 2). 1 error ref, 1 warning-only ref,
    // 1 suggestion-only ref.
    // The chips show only the number; their tooltip says what is counted.
    await expect(page.getByTitle('2 references fully verified', { exact: true })).toHaveText('2');
    await expect(page.getByTitle('1 reference with an error', { exact: true })).toHaveText('1');
    await expect(page.getByTitle('1 reference with a warning only', { exact: true })).toHaveText('1');
    await expect(page.getByTitle('1 reference with a suggestion only', { exact: true })).toHaveText('1');
    
    // Verify suggestion is displayed as "Suggestion:" not "Error:"
    await expect(page.getByText('Suggestion Ref', { exact: true })).toBeVisible();
    // Click to expand if needed
    const suggestionRef = page.getByText('Suggestion Ref', { exact: true });
    await suggestionRef.click();
    
    // The suggestion should show "Suggestion:" label with the arXiv URL
    await expect(page.getByText(/Suggestion:.*arXiv/i)).toBeVisible();
    
    // Verify the suggestion ref card specifically doesn't have "Error:" for the arXiv content
    // Get the parent container of the Suggestion Ref and verify it doesn't contain "Error:" before "arXiv"
    const suggestionCard = page.locator('.divide-y > div').filter({ hasText: 'Suggestion Ref' });
    // The suggestion card should contain "Suggestion:" but NOT "Error:" before the arXiv URL
    await expect(suggestionCard.getByText(/Suggestion:.*arXiv/i)).toBeVisible();
    // The arXiv text should not be labeled as "Error" in this card
    await expect(suggestionCard.locator('text=/^Error:.*arXiv/i')).not.toBeVisible();
  });
});

test('completed scans show citation numbering and only surface actual retractions', async ({ page }) => {
  const checkId = 401;
  const paperTitle = 'Numbered Citation Study';
  const reference = {
    index: 1, title: 'Cited Study', status: 'verified', doi: '10.1000/retracted',
    errors: [], warnings: [], suggestions: [],
  };
  const counts = { total_refs: 1, processed_refs: 1, errors_count: 0, warnings_count: 0, unverified_count: 0, refs_verified: 1 };
  const state = {
    startQueue: [{ checkId, sessionId: 'numbered-scan', paperTitle, paperSource: 'https://example.com/study', totalRefs: 1 }],
    history: [],
    details: {},
  };
  await setupApiMock(page, state);
  const { emit } = await setupWebSocketMock(page);

  let retractionFound = false;
  const lookup = new RegExp(`/api/check/${checkId}/retractions\\?wait=false$`);
  await page.route(lookup, route => route.fulfill({ json: retractionFound
    ? { pending: 0, results: [{ ...reference, status: 'retracted' }] }
    : { pending: 1, results: [] },
  }));
  const usageRequests = [];
  page.on('request', request => {
    if (/\/llm-usage|\/usage\/totals/.test(request.url())) usageRequests.push(request.url());
  });

  await page.goto('/');
  await choosePaperFile(page, 'example.com-study.txt');
  await page.getByRole('button', { name: 'Check References' }).click();
  await expect(page.getByRole('main').getByRole('button', { name: 'Cancel', exact: true })).toBeVisible();

  const completed = {
    ...state.details[checkId],
    ...counts,
    status: 'completed',
    results: [reference],
    citation_order: {
      has_text: true,
      scheme: 'bracket',
      badge: { label: '1 issue' },
      issues: [{ type: 'duplicate', severity: 'medium', marker: '[1]', detail: 'Reference index 1 is used by two entries.' }],
    },
  };
  state.details[checkId] = completed;
  state.history = [completed];
  const firstLookup = page.waitForResponse(response => lookup.test(response.url()));
  await emit('numbered-scan', { type: 'completed', check_id: checkId, ...counts });
  await firstLookup;

  const main = page.getByRole('main');
  await expect(main.getByRole('region', { name: 'Citation numbering' })).toContainText('Reference index 1 is used by two entries.');
  const paperCard = main.getByRole('region', { name: 'Paper status' });
  const share = paperCard.getByRole('button', { name: 'Share results', exact: true });
  const assistant = paperCard.getByRole('button', { name: 'Chat & Summarize', exact: true });
  const status = paperCard.getByText(/Completed • .* checked|Check completed/);
  await expect(share).toBeVisible();
  await expect(assistant).toBeVisible();
  await expect(status).toBeVisible();
  const statusBounds = await status.boundingBox();
  const assistantBounds = await assistant.boundingBox();
  expect(assistantBounds.y).toBeGreaterThanOrEqual(statusBounds.y + statusBounds.height);
  expect(Math.abs(assistantBounds.x - statusBounds.x)).toBeLessThanOrEqual(1);
  await assistant.click();
  await expect(paperCard.getByRole('tab', { name: 'Summarize', exact: true })).toBeVisible();
  await expect(paperCard.getByRole('tab', { name: 'Chat', exact: true })).toBeVisible();
  await expect(share).toBeVisible();
  await paperCard.getByRole('button', { name: 'Close assistant' }).click();
  await expect(paperCard.getByRole('button', { name: 'Close assistant' })).toHaveCount(0);
  await expect(main.getByRole('button', { name: /check citation numbering|check for retractions|gap finder|similar papers/i })).toHaveCount(0);
  await expect(main.getByRole('tab', { name: /similar papers|related papers|citation graph/i })).toHaveCount(0);
  await expect(main.getByRole('region', { name: 'Retracted references' })).toHaveCount(0);
  await expect(main.getByText(/Checking DOIs in OpenAlex|Retraction screening/)).toHaveCount(0);

  retractionFound = true;
  const alert = main.getByRole('region', { name: 'Retracted references' });
  await expect(alert).toContainText('1 reference flagged as retracted by OpenAlex.');
  await expect(alert).toContainText('Cited Study');
  await expect(alert.getByRole('link')).toHaveAttribute('href', 'https://doi.org/10.1000/retracted');
  expect(usageRequests).toEqual([]);
});

test('reference chat sits with Additional Info and opens below its buttons', async ({ page }) => {
  const check = {
    id: 403,
    paper_title: 'Paper With Reference Chat',
    paper_source: 'https://example.com/reference-chat',
    status: 'completed',
    total_refs: 1,
    results: [{
      index: 1,
      title: 'Reference With An Abstract',
      status: 'verified',
      errors: [],
      warnings: [],
      enrichment: { abstract: 'An example abstract.', tldr: 'An example claim.' },
    }],
  };
  await setupApiMock(page, { history: [check], details: { [check.id]: check } });
  await page.route('**/api/check/403/reference-fulltext', route => (
    route.fulfill({ json: { source: 'tldr', grounding: null } })
  ));
  await page.goto('/');
  await openRecentCheck(page, check.paper_title);

  const abstract = page.getByRole('button', { name: 'Abstract', exact: true });
  const claim = page.getByRole('button', { name: 'Claim', exact: true });
  const chat = page.getByRole('button', { name: 'Chat about this reference' });
  await expect(abstract).toBeVisible();
  await expect(claim).toBeVisible();
  await expect(chat).toBeVisible();
  const abstractBox = await abstract.boundingBox();
  const claimBox = await claim.boundingBox();
  const chatBox = await chat.boundingBox();
  expect(claimBox.x).toBeGreaterThan(abstractBox.x + abstractBox.width);
  const gapAfterClaim = chatBox.x - claimBox.x - claimBox.width;
  expect(gapAfterClaim).toBeGreaterThan(0);
  expect(gapAfterClaim).toBeLessThan(8);
  expect(Math.abs(chatBox.y + chatBox.height / 2 - abstractBox.y - abstractBox.height / 2)).toBeLessThan(2);
  const buttonColors = button => button.evaluate(element => {
    const { color, backgroundColor, borderColor } = getComputedStyle(element);
    return { color, backgroundColor, borderColor };
  });
  expect(await buttonColors(chat)).toEqual(await buttonColors(abstract));

  await chat.click();
  const details = page.getByRole('tablist').filter({ has: page.getByRole('tab', { name: 'Chat', exact: true }) });
  await expect(details).toBeVisible();
  const updatedAbstractBox = await abstract.boundingBox();
  const detailsBox = await details.boundingBox();
  expect(detailsBox.y).toBeGreaterThan(updatedAbstractBox.y + updatedAbstractBox.height);
  expect(detailsBox.x).toBeLessThan(updatedAbstractBox.x);
  expect(detailsBox.x + detailsBox.width).toBeGreaterThan(chatBox.x + chatBox.width);
  await page.getByRole('button', { name: 'Close assistant' }).click();
  await expect(chat).toBeVisible();
});

test('re-extraction sits next to Chat & Summarize with results in the card footer', async ({ page }) => {
  const check = {
    id: 405,
    paper_title: 'Paper With Re-extraction History',
    paper_source: 'https://example.com/re-extraction',
    status: 'completed',
    total_refs: 1,
    unverified_count: 1,
    results: [{ index: 1, title: 'Unverified Reference', status: 'unverified', errors: [], warnings: [] }],
  };
  const completion = 'Re-extracted 2 references. Searched all databases for 2 changed references; 0 unchanged.';
  const previous = 'Re-extracted 1 reference. Searched all databases for 1 changed reference; 0 unchanged.';
  await setupApiMock(page, { history: [check], details: { [check.id]: check } });
  await page.route(`**/api/history/${check.id}/reextract-errors`, route => route.fulfill({ json: {
    operations: [completion, previous].map((message, index) => ({
      operation_id: `re-extraction-${index}`,
      check_id: check.id,
      reference_key: 'check:reextract-errors',
      status: 'completed',
      progress: { message },
    })),
  } }));

  await page.goto('/');
  await openRecentCheck(page, check.paper_title);
  const card = page.getByRole('region', { name: 'Paper status' });
  const share = card.getByRole('button', { name: 'Share results', exact: true });
  const assistant = card.getByRole('button', { name: 'Chat & Summarize', exact: true });
  const action = card.getByRole('button', { name: 'Re-extract errors & unverified (1)' });
  const feedback = card.getByRole('region', { name: 'Reference re-extraction results' });
  const history = feedback.getByText('Previous re-extractions (1)', { exact: true });

  await expect(share).toBeVisible();
  await expect(action).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Re-extract errors & unverified (1)' })).toHaveCount(1);
  await expect(feedback.getByRole('status')).toHaveText(completion);
  const assistantBounds = await assistant.boundingBox();
  const actionBounds = await action.boundingBox();
  const feedbackBounds = await feedback.boundingBox();
  expect(actionBounds.x).toBeGreaterThanOrEqual(assistantBounds.x + assistantBounds.width);
  expect(actionBounds.y).toBeLessThan(assistantBounds.y + assistantBounds.height);
  expect(feedbackBounds.y).toBeGreaterThan(actionBounds.y + actionBounds.height);

  const priorRun = feedback.getByText(`Completed: ${previous}`, { exact: true });
  await expect(priorRun).toBeHidden();
  await history.click();
  await expect(priorRun).toBeVisible();

  await page.setViewportSize({ width: 375, height: 812 });
  await expect(share).toBeVisible();
  await expect(action).toBeVisible();
  expect(await card.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
});

test('Share results downloads the full list or selected custom lists', async ({ page }) => {
  const check = {
    id: 402,
    paper_title: 'Custom List Paper',
    paper_source: 'https://example.com/custom',
    status: 'completed',
    timestamp: '2026-01-01T10:00:00Z',
    total_refs: 1,
    results: [{ index: 1, title: 'Selected Reference', status: 'verified', errors: [], warnings: [] }],
    reference_lists: [
      { id: 'further_checks', name: 'Further Checks' },
      { id: 'librarian', name: 'Ask the librarian' },
      { id: 'follow-up', name: 'Follow-up' },
    ],
  };
  await setupApiMock(page, { history: [check], details: { [check.id]: check } });
  const exports = [];
  await page.route(/\/api\/export\/402\/file\?/, route => {
    exports.push(new URL(route.request().url()).searchParams);
    return route.fulfill({ contentType: 'text/html', body: '<html><body>SourceVerifier report</body></html>' });
  });
  await page.goto('/');
  await openRecentCheck(page, check.paper_title);
  await page.getByRole('button', { name: 'Share results', exact: true }).click();

  await expect(page.getByRole('heading', { name: 'Share results', exact: true })).toBeVisible();
  await expect(page.getByText('Includes the summary, verdict, and selected references.')).toBeVisible();
  await expect(page.getByRole('checkbox', { name: /summary|verdict|issues to address/i })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Done', exact: true })).toHaveCount(0);
  const lists = page.getByRole('group', { name: 'References to download' });
  await expect(lists.getByRole('checkbox')).toHaveCount(3);
  const fullList = lists.getByRole('checkbox', { name: 'Full Reference List' });
  const librarian = lists.getByRole('checkbox', { name: 'Ask the librarian' });
  const followUp = lists.getByRole('checkbox', { name: 'Follow-up' });
  await expect(fullList).toBeChecked();
  await expect(librarian).not.toBeChecked();
  await expect(followUp).not.toBeChecked();

  const download = page.getByRole('button', { name: /^Download / });
  await expect(download).toHaveCount(1);
  const fullDownload = page.waitForEvent('download');
  await download.click();
  expect((await fullDownload).suggestedFilename()).toBe('Custom-List-Paper.html');
  expect(exports[0].has('review_lists')).toBe(false);
  expect(exports[0].get('fmt')).toBe('html');

  await librarian.check();
  await followUp.check();
  await expect(fullList).not.toBeChecked();
  const customDownload = page.waitForEvent('download');
  await download.click();
  expect((await customDownload).suggestedFilename()).toBe('Custom-List-Paper.html');
  expect(exports[1].get('review_lists')).toBe('librarian,follow-up');
});
