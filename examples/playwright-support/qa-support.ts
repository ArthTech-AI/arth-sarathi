/**
 * qa-support.ts — Shared Playwright helpers for the claude-agents QA suite.
 *
 * Used by the qa-e2e agent and downstream project E2E tests to provide:
 * - axe-core accessibility injection
 * - Network failure recording (5xx detection)
 * - Console error recording
 * - Auth fixture (env-var based, graceful skip)
 * - Animation suppression (deterministic screenshots)
 * - Network mocking (page.route() interceptor)
 *
 * Peer dependencies (install in your project):
 *   npm install --save-dev @playwright/test @axe-core/playwright
 *
 * Usage:
 *   import { injectAxe, recordNetwork, recordConsole, authFixture,
 *            suppressAnimations, mockNetwork } from './qa-support';
 */

// ---------------------------------------------------------------------------
// Type imports — peer deps declared but not bundled.
// The `typeof import(...)` pattern avoids hard failures when deps are absent.
// ---------------------------------------------------------------------------

import type { Page, Response as PlaywrightResponse } from '@playwright/test';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/** Result of an axe-core run. Mirrors @axe-core/playwright AxeResults shape. */
export interface AxeResults {
  violations: AxeViolation[];
  passes: unknown[];
  incomplete: unknown[];
  inapplicable: unknown[];
}

export interface AxeViolation {
  id: string;
  impact: 'minor' | 'moderate' | 'serious' | 'critical' | null;
  description: string;
  help: string;
  helpUrl: string;
  nodes: Array<{
    target: string[];
    html: string;
    failureSummary: string;
  }>;
}

export interface AxeOptions {
  /** Fail (throw) when violations of this severity or higher are found. */
  failOn: 'critical' | 'serious';
}

export interface NetworkFailure {
  url: string;
  status: number;
  flowStep?: string;
}

export interface NetworkMonitor {
  /** Call after flows complete to retrieve collected failures. */
  failures: NetworkFailure[];
}

export interface ConsoleError {
  message: string;
  type: string;
  flowStep?: string;
}

export interface ConsoleMonitor {
  errors: ConsoleError[];
}

export interface MockDefinition {
  /** URL glob pattern, e.g. "https://api.stripe.com/**" */
  pattern: string;
  response: {
    status?: number;
    contentType?: string;
    body?: string;
  };
}

// ---------------------------------------------------------------------------
// injectAxe — US-4
// ---------------------------------------------------------------------------

/**
 * Injects @axe-core/playwright into the page and runs an accessibility audit.
 *
 * Throws an Error if any violation at or above `failOn` severity is found,
 * causing the test to fail with structured violation details.
 *
 * @param page  Playwright Page object
 * @param opts  Options (failOn severity threshold)
 * @returns     Full AxeResults for downstream inspection
 *
 * @example
 * await page.goto('/dashboard');
 * await suppressAnimations(page);
 * const results = await injectAxe(page, { failOn: 'serious' });
 * // fails on serious AND critical — matches US-4 / SC-4 requirement
 */
export async function injectAxe(
  page: Page,
  opts: AxeOptions = { failOn: 'serious' },
): Promise<AxeResults> {
  // Dynamic import so missing peer dep fails with a clear message, not a
  // module-not-found crash at import time.
  let AxeBuilder: typeof import('@axe-core/playwright').default;
  try {
    const mod = await import('@axe-core/playwright');
    AxeBuilder = mod.default;
  } catch {
    console.warn(
      '[qa-support] @axe-core/playwright not installed — accessibility checks skipped. ' +
      'Install with: npm install --save-dev @axe-core/playwright',
    );
    return { violations: [], passes: [], incomplete: [], inapplicable: [] };
  }

  const results: AxeResults = await new AxeBuilder({ page }).analyze() as unknown as AxeResults;

  const severityRank: Record<string, number> = {
    minor: 1,
    moderate: 2,
    serious: 3,
    critical: 4,
  };
  const threshold = severityRank[opts.failOn] ?? 4;

  const blocking = results.violations.filter(
    (v) => severityRank[v.impact ?? 'minor'] >= threshold,
  );

  if (blocking.length > 0) {
    const details = blocking
      .map(
        (v) =>
          `  [${v.impact}] ${v.id}: ${v.help}\n` +
          v.nodes.map((n) => `    element: ${n.target.join(', ')}`).join('\n') +
          `\n    remediation: ${v.helpUrl}`,
      )
      .join('\n');
    throw new Error(
      `axe-core found ${blocking.length} ${opts.failOn}+ violation(s):\n${details}`,
    );
  }

  return results;
}

// ---------------------------------------------------------------------------
// recordNetwork — US-6
// ---------------------------------------------------------------------------

/**
 * Registers a page.on('response') listener for the given URL patterns and
 * collects any 5xx responses as NetworkFailure entries.
 *
 * Call BEFORE page.goto(). Call monitor.failures after flows complete.
 *
 * @param page      Playwright Page object
 * @param patterns  URL substring patterns to monitor (e.g. ['/api/', '/v1/'])
 * @returns         NetworkMonitor with live-updating `failures` array
 *
 * @example
 * const net = recordNetwork(page, ['/api/']);
 * await page.goto('/dashboard');
 * // ... run flows ...
 * if (net.failures.length > 0) { ... }
 */
export function recordNetwork(page: Page, patterns: string[]): NetworkMonitor {
  const failures: NetworkFailure[] = [];

  page.on('response', (response: PlaywrightResponse) => {
    const url = response.url();
    const status = response.status();
    const matched = patterns.some((p) => url.includes(p));
    if (matched && status >= 500) {
      failures.push({ url, status });
    }
  });

  return { failures };
}

// ---------------------------------------------------------------------------
// recordConsole — US-2, US-6
// ---------------------------------------------------------------------------

/**
 * Registers a page.on('console') listener and collects error-level messages.
 *
 * Call BEFORE page.goto(). Messages matching Error|Uncaught are flagged CRITICAL
 * by the qa-e2e agent; other error-level messages are WARNING.
 *
 * @param page  Playwright Page object
 * @returns     ConsoleMonitor with live-updating `errors` array
 *
 * @example
 * const console = recordConsole(page);
 * await page.goto('/login');
 * // ... run flows ...
 * if (console.errors.length > 0) { ... }
 */
export function recordConsole(page: Page): ConsoleMonitor {
  const errors: ConsoleError[] = [];

  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      errors.push({ message: msg.text(), type: msg.type() });
    }
  });

  return { errors };
}

// ---------------------------------------------------------------------------
// authFixture — EC-8
// ---------------------------------------------------------------------------

/**
 * Reads QA_USERNAME and QA_PASSWORD from environment and performs a login flow.
 *
 * Returns false and logs a structured skip warning when credentials are absent.
 * Never throws on missing credentials — the caller should skip auth-dependent flows.
 *
 * Adapt the login form selectors to match the project's actual auth UI.
 *
 * @param page  Playwright Page object
 * @returns     true if authenticated, false if skipped
 *
 * @example
 * const authed = await authFixture(page);
 * if (!authed) return; // skip auth-dependent flows
 */
export async function authFixture(page: Page): Promise<boolean> {
  const username = process.env['QA_USERNAME'];
  const password = process.env['QA_PASSWORD'];

  if (!username || !password) {
    console.warn(
      '[qa-support] Auth flows skipped — set QA_USERNAME and QA_PASSWORD to enable.',
    );
    return false;
  }

  // Navigate to login page. The qa-e2e agent should adapt these selectors
  // to the actual project login form (data-testid, role, or label selectors).
  await page.goto('/login');
  await page.waitForLoadState('networkidle');

  // Attempt common selector patterns — adapt as needed for the project.
  const emailField =
    page.locator('[data-testid="email"]').or(
      page.locator('[name="email"]').or(
        page.locator('[type="email"]'),
      ),
    );
  const passwordField =
    page.locator('[data-testid="password"]').or(
      page.locator('[name="password"]').or(
        page.locator('[type="password"]'),
      ),
    );
  const submitButton =
    page.locator('[data-testid="submit"]').or(
      page.locator('[type="submit"]'),
    );

  await emailField.first().fill(username);
  await passwordField.first().fill(password);
  await submitButton.first().click();
  await page.waitForLoadState('networkidle');

  return true;
}

// ---------------------------------------------------------------------------
// suppressAnimations — EC-6
// ---------------------------------------------------------------------------

/**
 * Injects a CSS style tag that sets all animation and transition durations to 0s.
 *
 * Call after page.goto() and before taking screenshots or running axe-core.
 * This ensures deterministic pixel captures regardless of CSS animations.
 *
 * @param page  Playwright Page object
 *
 * @example
 * await page.goto('/');
 * await suppressAnimations(page);
 * // now safe to screenshot or run axe
 */
export async function suppressAnimations(page: Page): Promise<void> {
  await page.addStyleTag({
    content: `
      *, *::before, *::after {
        animation-duration: 0s !important;
        animation-delay: 0s !important;
        transition-duration: 0s !important;
        transition-delay: 0s !important;
      }
    `,
  });
}

// ---------------------------------------------------------------------------
// mockNetwork — EC-10
// ---------------------------------------------------------------------------

/**
 * Registers page.route() interceptors for the given URL patterns.
 *
 * Use to mock external APIs (Stripe, Stytch, etc.) that are unavailable in CI.
 * Call BEFORE page.goto().
 *
 * @param page   Playwright Page object
 * @param mocks  Array of { pattern, response } to intercept
 *
 * @example
 * await mockNetwork(page, [
 *   { pattern: 'https://api.stripe.com/**',
 *     response: { status: 200, body: '{"id":"mock_pi_123"}' } },
 * ]);
 * await page.goto('/checkout');
 */
export async function mockNetwork(
  page: Page,
  mocks: MockDefinition[],
): Promise<void> {
  for (const mock of mocks) {
    await page.route(mock.pattern, (route) => {
      route.fulfill({
        status: mock.response.status ?? 200,
        contentType: mock.response.contentType ?? 'application/json',
        body: mock.response.body ?? '{}',
      });
    });
  }
}
