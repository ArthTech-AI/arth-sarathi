# qa-support.ts — Playwright QA Helpers

Shared helpers for the claude-agents QA suite. Used by the `qa-e2e` agent and
downstream project E2E tests.

## Install peer dependencies

```bash
npm install --save-dev @playwright/test @axe-core/playwright
```

## Usage

```typescript
import {
  injectAxe,
  recordNetwork,
  recordConsole,
  authFixture,
  suppressAnimations,
  mockNetwork,
} from './qa-support';

test('homepage a11y + network + console', async ({ page }) => {
  // Register listeners BEFORE navigation
  const net = recordNetwork(page, ['/api/']);
  const con = recordConsole(page);

  // Mock external APIs for CI
  await mockNetwork(page, [
    { pattern: 'https://api.stripe.com/**', response: { status: 200, body: '{}' } },
  ]);

  await page.goto('/');
  await suppressAnimations(page);     // deterministic screenshots
  await injectAxe(page, { failOn: 'critical' }); // throws on a11y violations

  // Check collected failures after flows
  expect(net.failures).toHaveLength(0);
  expect(con.errors).toHaveLength(0);
});

test('auth flow', async ({ page }) => {
  const authed = await authFixture(page); // reads QA_USERNAME / QA_PASSWORD
  if (!authed) return; // skip gracefully if env vars absent
  await expect(page).toHaveURL('/dashboard');
});
```

## API

| Export | Description |
|--------|-------------|
| `injectAxe(page, { failOn })` | Runs axe-core; throws on critical/serious violations |
| `recordNetwork(page, patterns)` | Listens for 5xx responses on matching URLs |
| `recordConsole(page)` | Listens for error-level console messages |
| `authFixture(page)` | Logs in via `QA_USERNAME`/`QA_PASSWORD`; returns false if absent |
| `suppressAnimations(page)` | Sets all animation/transition durations to 0s |
| `mockNetwork(page, mocks)` | Intercepts URL patterns with configured responses |

See [`qa-support.ts`](./qa-support.ts) for full TSDoc.
