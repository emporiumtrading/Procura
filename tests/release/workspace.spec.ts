import { expect, test } from '@playwright/test';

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
