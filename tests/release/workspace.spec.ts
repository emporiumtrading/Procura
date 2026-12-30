import { expect, test, type Page } from '@playwright/test';

test('query flags cannot unlock the workspace', async ({ page }) => {
  await page.goto('/?e2e=1#/workspace/example');
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
  await expect(page.getByText('Prepare manual filing')).toHaveCount(0);
});

test('failed sign-in leaves the login form visible', async ({ page }) => {
  await page.route('**/auth/v1/token**', (route) =>
    route.fulfill({
      status: 400,
      json: { error: 'invalid_grant', message: 'Invalid login credentials' },
    })
  );
  await page.goto('/');
  await page.getByPlaceholder('Email address').fill('invalid@example.invalid');
  await page.getByPlaceholder('Password', { exact: true }).fill('synthetic-input');
  await page.getByRole('button', { name: 'Sign In' }).click();
  await expect(page.getByText(/invalid login|invalid email|incorrect/i)).toBeVisible();
});

test('filing failure, recovery and receipt state survive reload', async ({ page }) => {
  const user = await workspaceAccount(page);
  let state = '';
  let requests = 0;
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/users/me')) {
      return route.fulfill({ json: { data: { ...user, role: 'contract_officer' } } });
    }
    if (path.endsWith('/finalize')) {
      requests++;
      return route.fulfill({ json: { status: 'failed', error: 'Reconcile with portal' } });
    }
    if (!path.endsWith('/submissions/example')) return route.fulfill({ json: { data: [] } });
    const handoff = { state, id: 'job', package_sha256: 'b'.repeat(64), receipt: 'R-TEST' };
    const data = {
      id: 'example',
      title: 'Synthetic proposal',
      package_version: 3,
      status: state === 'confirmed' ? 'submitted' : 'approved',
      approval_status: 'complete',
      handoffs: state ? [handoff] : [],
      files: [],
      tasks: [],
    };
    return route.fulfill({ json: { data } });
  });
  await page.goto('/#/workspace/example');
  page.once('dialog', (dialog) => dialog.accept());
  await page.getByRole('button', { name: 'Prepare manual filing' }).click();
  await expect(page.getByText(/Reconcile with portal/)).toBeVisible();
  for (const [next, label] of [
    ['prepared', 'Prepared for manual filing'],
    ['needs_review', 'Awaiting independent administrator review'],
    ['confirmed', 'Receipt verified'],
  ]) {
    state = next;
    await page.reload();
    await expect(page.getByText(label)).toBeVisible();
    await expect(page.getByText('Prepare manual filing', { exact: true })).toHaveCount(0);
  }
  expect(requests).toBe(1);
});

test('recovery targets the reset form on the same origin', async ({ page }) => {
  let redirect = '';
  await page.route('**/auth/v1/recover**', (route) => {
    redirect = new URL(route.request().url()).searchParams.get('redirect_to') || '';
    return route.fulfill({ json: {} });
  });
  await page.goto('/');
  await page.getByText('Forgot password?').click();
  await page.getByPlaceholder('Email address').fill('fixture@example.invalid');
  await page.getByRole('button', { name: 'Send Reset Link' }).click();
  await expect(page.getByText('Password reset email sent!')).toBeVisible();
  expect(redirect).toBe(new URL(page.url()).origin + '/#/reset-password');
});

async function workspaceAccount(page: Page) {
  const user = { id: 'officer', aud: 'authenticated', email: 'pilot@example.invalid' };
  await page.addInitScript((user) => {
    const session = {
      user,
      access_token: 'local-synthetic',
      refresh_token: 'local-only',
      expires_at: Math.floor(Date.now() / 1000) + 3600,
      token_type: 'bearer',
    };
    localStorage.setItem('procura-auth-token', JSON.stringify(session));
  }, user);
  await page.route('**/auth/v1/**', (route) => route.fulfill({ json: user }));
  return user;
}

for (const outcome of ['HTML fallback', 'wrong digest', 'other submission', 'pending scan']) {
  test(`an upload with ${outcome} stops the batch without replay`, async ({ page }) => {
    const user = await workspaceAccount(page);
    let writes = 0;
    await page.route('**/api/**', (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/users/me')) {
        return route.fulfill({ json: { data: { ...user, role: 'contract_officer' } } });
      }
      if (path.endsWith('/submissions/example/files')) {
        writes++;
        if (outcome === 'HTML fallback') {
          return route.fulfill({ contentType: 'text/html', body: '<html></html>' });
        }
        return route.fulfill({
          status: 201,
          json: {
            id: 'file',
            submission_id: outcome === 'other submission' ? 'other' : 'example',
            file_size: 3,
            scan_status: outcome === 'pending scan' ? 'pending' : 'clean',
            content_sha256:
              outcome === 'wrong digest'
                ? '0'.repeat(64)
                : 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
          },
        });
      }
      const data = { id: 'example', title: 'Fixture', files: [], tasks: [], status: 'draft' };
      return route.fulfill({ json: { data } });
    });
    await page.goto('/#/workspace/example');
    const file = { name: 'one.txt', mimeType: 'text/plain', buffer: Buffer.from('abc') };
    await page.locator('input[type=file]').setInputFiles([file, { ...file, name: 'two.txt' }]);
    await expect(page.getByText(/Upload unconfirmed/)).toBeVisible();
    expect(writes).toBe(1);
  });
}

test('the browser blocks a package whose bytes differ from the handoff', async ({ page }) => {
  const user = await workspaceAccount(page);
  let downloads = 0;
  page.on('download', () => downloads++);
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/users/me')) {
      return route.fulfill({ json: { data: { ...user, role: 'contract_officer' } } });
    }
    if (path.endsWith('/package')) {
      return route.fulfill({ contentType: 'application/zip', body: 'different bytes' });
    }
    const data = {
      id: 'example',
      title: 'Fixture',
      files: [],
      tasks: [],
      status: 'approved',
      handoffs: [{ state: 'prepared', id: 'job', package_sha256: 'b'.repeat(64) }],
    };
    return route.fulfill({ json: { data } });
  });
  await page.goto('/#/workspace/example');
  await page.getByRole('button', { name: 'Download package' }).click();
  await expect(page.getByText(/does not match the recorded SHA-256/)).toBeVisible();
  expect(downloads).toBe(0);
});

test('editing a provider key clears the prior result and removal needs confirmation', async ({
  page,
}) => {
  const user = await workspaceAccount(page);
  let tests = 0;
  let removes = 0;
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/users/me')) {
      return route.fulfill({ json: { data: { ...user, role: 'admin' } } });
    }
    if (path.endsWith('/settings/api-keys')) {
      const key = { label: 'Fixture', category: 'ai', configured: true, source: 'database' };
      return route.fulfill({ json: { keys: { GOOGLE_API_KEY: key } } });
    }
    if (path.endsWith('/GOOGLE_API_KEY/test')) {
      tests++;
      return route.fulfill({ json: { success: true, provider: 'google', model: 'fixture' } });
    }
    if (path.endsWith('/GOOGLE_API_KEY') && route.request().method() === 'DELETE') {
      removes++;
      return route.fulfill({ json: { success: false } });
    }
    return route.fulfill({ json: { llm_provider: 'google', llm_model: 'fixture' } });
  });
  await page.goto('/#/settings');
  const check = page.getByRole('button', { name: 'Test', exact: true });
  await check.click();
  const success = page.getByText('Structured response verified for google / fixture');
  await expect(success).toBeVisible();
  const input = page.getByLabel('Fixture API key');
  await input.fill('synthetic-input');
  await expect(check).toBeDisabled();
  await expect(success).toHaveCount(0);
  await input.clear();
  await page.getByRole('button', { name: 'Remove' }).click();
  await expect(page.getByText(/Key removal unconfirmed/)).toBeVisible();
  await expect(page.getByText('Configured', { exact: true })).toBeVisible();
  expect(tests).toBe(1);
  expect(removes).toBe(1);
});

test('list views render unwrapped rows and the server decides audit verification', async ({
  page,
}) => {
  const user = await workspaceAccount(page);
  let valid = true;
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/users/me')) {
      return route.fulfill({ json: { data: { ...user, role: 'admin' } } });
    }
    if (path.endsWith('/verify')) {
      return route.fulfill({ json: { success: valid, message: valid ? 'Verified' : 'Failed' } });
    }
    const row = {
      id: 'fixture',
      title: path.endsWith('/opportunities') ? 'Synthetic opportunity' : 'Synthetic submission',
      external_ref: 'SYN-001',
      agency: 'Fixture',
      status: 'new',
      source: 'fixture',
      receipt_id: 'SYN-RECEIPT',
      timestamp: '2026-01-01T00:00:00Z',
    };
    if (/\/(opportunities|submissions|audit-logs)$/.test(path)) {
      return route.fulfill({ json: { success: true, data: [row], total: 1 } });
    }
    return route.fulfill({ json: { data: [] } });
  });
  await page.goto('/#/dashboard');
  await expect(page.getByText('Synthetic opportunity', { exact: true }).first()).toBeVisible();
  await page.goto('/#/submissions');
  await expect(page.getByText('Synthetic submission', { exact: true }).first()).toBeVisible();
  await page.goto('/#/audit');
  await expect(page.getByText('SYN-RECEIPT')).toBeVisible();
  const verify = page.getByTitle('Verify cryptographic integrity');
  await verify.click();
  await expect(verify).toHaveText('Verified');
  valid = false;
  await verify.click();
  await expect(verify).toHaveText('Failed');
});
