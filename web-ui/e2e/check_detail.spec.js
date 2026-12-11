import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { verifyDetail } from '../src/spikes/verify-detail.mjs';

test('check detail: document, states, filter, lists, removal, sharing, chat and 390px', async ({ page }) => {
  test.setTimeout(120_000);
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/llm-configs') return route.fulfill({ json: [{ id: 1, name: 'Local vLLM', provider: 'vllm', model: 'ds41', is_default: true, has_key: true }] });
    return route.fulfill({ status: 404, json: { detail: 'Not in the fixture' } });
  });
  await page.goto('/');
  await verifyDetail(page, {
    expect,
    shot: () => {},
    checkA11y: async (target, label, selector) => {
      const { violations } = await new AxeBuilder({ page: target }).include(selector)
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
      expect(violations.filter(({ impact }) => impact === 'serious' || impact === 'critical'), label).toEqual([]);
    },
  });
});
