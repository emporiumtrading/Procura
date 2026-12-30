// Packaged TLS fixture by default. The staging workflow explicitly selects a reviewed host.
import { URL } from 'node:url';
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { Buffer } from 'node:buffer';
import process, { env, stdout } from 'node:process';
import { setTimeout as delay } from 'node:timers/promises';

import { stage, fixtureGuard } from './release_target.mjs';
assert.equal(env.RUNNER_ENVIRONMENT, 'github-hosted');
const hosted = env.PROCURA_STAGING_CHECK === 'yes';
const {root, auth, account, revision} = hosted ? stage(env) : {
  root: 'https://localhost:8443', auth: 'https://localhost:8443',
  account: JSON.parse(readFileSync(0, 'utf8')), revision:env.PROCURA_REVISION,
};
const {fetch} = globalThis;
assert.ok(env.PROCURA_BROWSER_HOME);
const browser = await chromium.launch({
  env: { HOME: env.PROCURA_BROWSER_HOME, PATH: env.PATH, LANG: 'C.UTF-8' },
});
try {
  const page = await browser.newPage({serviceWorkers:'block'});
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('console', (msg) => {
    if (/Content Security Policy|blocked by CORS|Refused to (load|connect)/i.test(msg.text())) {
      errors.push(msg.type());
    }
  });
  const guard = account.sid && !account.packageSha
    ? fixtureGuard({root, auth, account, revision}, 'staging')
    : null;
  if (guard) {
    // Let Chromium handle the actual TLS, preflight and response. Inspect every
    // request, including redirect hops. Never replay a request via route.fetch.
    const session = await page.context().newCDPSession(page);
    session.on('Fetch.requestPaused', async ({requestId, request, redirectedRequestId}) => {
      const url = new URL(request.url);
      if (redirectedRequestId || !guard.permit(request.method, request.url)) {
        errors.push('unexpected request');
        await session.send('Fetch.failRequest', {requestId, errorReason:'BlockedByClient'});
      } else if (url.origin === root && url.pathname.startsWith('/api/feeds/')) {
        await session.send('Fetch.fulfillRequest', {requestId, responseCode:200,
          responseHeaders:[{name:'Content-Type',value:'application/json'}],
          body:Buffer.from('{"data":[]}').toString('base64')});
      } else {
        await session.send('Fetch.continueRequest', {requestId});
      }
    });
    await session.send('Fetch.enable', {patterns:[{urlPattern:'*',requestStage:'Request'}]});
  } else {
    // Other browser scenarios run exclusively on the local CI stack.
    assert.ok(!hosted);
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin !== root) return route.abort();
      if (url.pathname.startsWith('/api/feeds/')) return route.fulfill({json:{data:[]}});
      return route.continue();
    });
  }
  const waitForSession = async (expected) => {
    // Observe the browser context without evaluating a script inside the release page.
    for (let attempt = 0; attempt < 60; attempt++) {
      const state = await page.context().storageState();
      const site = state.origins.find(item => item.origin === root);
      const exists = Boolean(site?.localStorage.some(item => item.name === 'procura-auth-token'));
      if (exists === expected) return;
      await delay(100);
    }
    throw new Error('Unexpected local session state');
  };
  const submit = name => page.getByRole('button', {name, exact:true}).click();
  const email = () => page.getByPlaceholder('Email address').fill(account.email);
  const login = async (password) => {
    if (guard) {
      const read = async path => {
        const response = await page.goto(root + path);
        assert.equal(response.url(), root + path);
        assert.equal(response.status(), 200);
        assert.match(response.headers()['content-type'], /^application\/json\b/);
        return response.json();
      };
      guard.ready(await read('/release.json'), await read('/api/health'));
      stdout.write('PASS frontend and API identify the same ready revision '+revision+'\n');
    }
    const response = await page.goto(root);
    assert.equal(response.url(), root+'/');
    const security = await response.securityDetails();
    assert.ok(security);
    if (!hosted) {
      assert.equal(security.subjectName, 'localhost');
      assert.equal(security.issuer, 'Procura isolated CI');
    }
    assert.ok(response.headers()['content-security-policy']?.includes("connect-src 'self'"));
    await email();
    await page.getByPlaceholder('Password', {exact:true}).fill(password);
    const token = guard && page.waitForResponse(r =>
      r.url().startsWith(auth+'/auth/v1/token?') && r.request().method() === 'POST');
    await submit('Sign In');
    await page.waitForURL('**/#/dashboard');
    await page.getByTitle('Sign out').waitFor();
    await waitForSession(true);
    const loginUser = guard && (await (await token).json()).user;
    const identity = guard && page.waitForResponse(r =>
      r.url() === root+'/api/admin/users/me' && r.request().method() === 'GET');
    await page.reload();
    await page.getByTitle('Sign out').waitFor();
    if (guard) guard.identify({user:loginUser}, await (await identity).json());
    if (account.receipt) {
      assert.ok(!hosted);
      await page.getByText('Synthetic request', {exact:true}).first().waitFor();
      await page.goto(root + '/#/submissions');
      await page.getByText('Synthetic request', {exact:true}).first().waitFor();
      await page.goto(root + '/#/audit');
      await page.getByText(account.receipt, {exact:true}).waitFor();
      const verify = page.getByTitle('Verify cryptographic integrity');
      await verify.click();
      await page.getByRole('button', {name:'Verified',exact:true}).waitFor();
      await page.reload();
      await page.getByText(account.receipt, {exact:true}).waitFor();
      assert.deepEqual(errors, []);
      stdout.write('PASS private browser UAT dashboard, submission, signed receipt verification and reload\n');
      return;
    }
    if (account.libraryOnly) {
      await page.goto(root + '/#/documents');
      await page.getByRole('heading', {name:'Synthetic qualifications'}).waitFor();
      assert.equal(await page.getByRole('button', {name:'Upload Document'}).count(), 0);
      assert.equal(await page.getByRole('button', {name:/^Archive /}).count(), 0);
      assert.deepEqual(errors, []);
      stdout.write('PASS viewer sees library metadata without upload or archive controls\n');
      return;
    }
    if (account.model) {
      await page.goto(root + '/#/settings');
      await submit('General');
      const model = page.getByLabel('Proposal model');
      assert.equal(await model.inputValue(), account.model);
      const provider = page.getByLabel('Proposal provider');
      await provider.selectOption('freellmapi');
      await submit('Save Changes');
      await page.getByRole('button', {name:'Save Changes'}).waitFor({state:'hidden'});
      await page.reload();
      await submit('General');
      assert.equal(await provider.inputValue(), 'freellmapi');
      assert.equal(await model.inputValue(), 'procura-synthetic-v1');
      await provider.selectOption('google');
      stdout.write('PASS FreeLLMAPI administrator selection and reload with the pinned synthetic model\n');
      await model.fill('invalid-model');
      await submit('Save Changes');
      await page.getByText(/Settings save unconfirmed/).waitFor();
      assert.equal(await model.inputValue(), 'invalid-model');
      await model.fill('');
      await submit('Save Changes');
      await page.getByRole('button', {name:'Save Changes'}).waitFor({state:'hidden'});
      assert.equal(await model.inputValue(), account.model);
      await page.reload();
      await submit('General');
      assert.equal(await model.inputValue(), account.model);
      assert.deepEqual(errors, []);
      stdout.write('PASS admin settings rejected invalid model, retained edits and reloaded effective default\n');
      return;
    }
    if (account.sid) {
      const draft = account.packageSha ? null : page.waitForResponse(r =>
        r.url() === root + '/api/submissions/' + account.sid && r.request().method() === 'GET');
      await page.goto(root + '/#/workspace/' + account.sid);
      if (account.packageSha) {
        const file = page.waitForEvent('download');
        await submit('Download package');
        const archive = await file;
        assert.equal(archive.suggestedFilename(), 'proposal-' + account.sid + '.zip');
        assert.equal(createHash('sha256').update(readFileSync(await archive.path())).digest('hex'), account.packageSha);
        assert.deepEqual(errors, []);
        stdout.write('PASS browser exported the byte-identical approved package after container restart\n');
        return;
      }
      guard.authorize(await (await draft).json());
      await page.getByText('No documents uploaded yet.').waitFor();
      const body = Buffer.from('Synthetic proposal exhibit');
      const path = root + '/api/submissions/' + account.sid + '/files';
      const upload = page.waitForResponse(r => r.url() === path && r.request().method() === 'POST');
      await page.locator('input[type=file]').setInputFiles({
        name: 'sample.txt', mimeType: 'text/plain', buffer: body
      });
      const result = await upload;
      assert.equal(result.status(), 201);
      const receipt = await result.json();
      assert.equal(receipt.scan_status, 'clean');
      assert.ok(receipt.id);
      assert.equal(receipt.uploaded_by, loginUser.id);
      assert.equal(receipt.submission_id, account.sid);
      await page.getByText('sample.txt', {exact:true}).waitFor();
      const metadata = page.waitForResponse(r => r.url() === root + '/api/submissions/' + account.sid);
      await page.reload();
      const reloaded = await (await metadata).json();
      assert.equal(reloaded.owner_id, loginUser.id);
      assert.equal(reloaded.files.length, 1);
      assert.equal(reloaded.files[0].id, receipt.id);
      assert.equal(reloaded.files[0].content_sha256, createHash('sha256').update(body).digest('hex'));
      const download = page.waitForEvent('download');
      await submit('Download sample.txt');
      const file = await download;
      assert.equal(file.suggestedFilename(), 'sample.txt');
      assert.deepEqual(readFileSync(await file.path()), body);
      guard.downloaded();
      const logout = page.waitForResponse(r => r.url().split('?')[0] === auth+'/auth/v1/logout' &&
        r.request().method() === 'POST');
      await page.getByTitle('Sign out').click();
      assert.ok((await logout).ok());
      await waitForSession(false);
      await page.reload();
      await page.getByRole('heading', {name:'Welcome back'}).waitFor();
      assert.deepEqual(errors, []);
      stdout.write('PASS same-origin browser upload, scanned JSON, reload and byte-identical download without CSP or CORS errors\n');
      stdout.write('PASS officer profile and owner matched, one upload, logout acknowledged and session absent after reload\n');
      return;
    }
    if (account.libraryUpload) {
      await page.goto(root + '/#/documents');
      await submit('Upload Document');
      await page.getByPlaceholder(/Company Capability Statement/).fill('Synthetic qualifications');
      await page.locator('input[type=file]').setInputFiles({
        name: 'library.txt', mimeType:'text/plain', buffer: Buffer.from('First synthetic version')
      });
      await submit('Upload');
      await page.getByRole('button', {name:'Archive Synthetic qualifications'}).waitFor();
      stdout.write('PASS browser library upload with file selected after name\n');
      assert.deepEqual(errors, []);
      return;
    }
    await page.goto(root + '/#/admin');
    await page.waitForURL('**/#/access-denied');
    await page.getByTitle('Sign out').click();
    await page.getByRole('heading', {name:'Welcome back'}).waitFor();
    await waitForSession(false);
    await page.goto(root + '/#/workspace/fixture');
    await page.getByRole('heading', {name:'Welcome back'}).waitFor();
  };
  await login(account.password);
  if (!account.receipt && !account.sid && !account.model && !account.libraryOnly && !account.libraryUpload) {
    stdout.write('PASS browser sign-in, reload, restricted route, logout and session removal\n');
    await page.getByText('Forgot password?').click();
    await email();
    await submit('Send Reset Link');
    await page.getByText('Password reset email sent!').waitFor();
    const inbox = 'http://127.0.0.1:54324/api/v1';
    let link;
    for (let count=0;count<20 && !link;count++) {
      const mail = await (await fetch(inbox+'/messages')).json();
      const message = mail.messages?.find(m=>m.To.some(t=>t.Address===account.email));
      if(message) {
        const item = await (await fetch(inbox+'/message/'+message.ID)).json();
        link = item.HTML.match(/href="([^"]*\/verify\?[^"]*)"/i)?.[1]?.replaceAll('&amp;', '&');
      }
      if(!link) await delay(500);
    }
    if (!link || new URL(link).origin !== 'http://127.0.0.1:54321') throw new Error('Local verification link missing');
    const response = await fetch(link, {redirect:'manual'});
    const target = response.headers.get('location');
    if(!target || new URL(target).origin !== root) throw new Error('Unexpected recovery origin');
    const replay = await fetch(link, {redirect:'manual'});
    const rejected = replay.headers.get('location');
    if (!rejected || new URL(rejected).origin !== root || !/[?#&]error=/.test(rejected) ||
        /access_token=|refresh_token=/.test(rejected)) throw new Error('Recovery replay was not rejected');
    await page.goto(target).catch(()=>{ throw new Error('Recovery navigation failed'); });
    const password = randomBytes(20).toString('hex')+'Z7!a';
    await page.getByPlaceholder(/^Min\. 12/).fill(password);
    await page.getByPlaceholder('Repeat password').fill(password);
    await submit('Update Password');
    await page.getByText('Password updated. Please sign in again.').waitFor();
    await waitForSession(false);
    await login(password);
    assert.deepEqual(errors,[]);
    stdout.write('PASS local email recovery, password update, reauthentication and CSP checks\n');
  }
} catch (error) {
  if (!hosted) throw error;
  // Browser errors may contain request details. Keep hosted output limited to fixed messages.
  stdout.write('Staging browser verification failed. Review the last completed step.\n');
  process.exitCode = 1;
} finally {
  await browser.close();
}
