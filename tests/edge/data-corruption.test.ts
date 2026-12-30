import { expect, it } from 'vitest';
import api from '../../lib/api';
import { json, transport } from '../transport';

it('rejects an SPA fallback instead of accepting an empty filing response', async () => {
  transport.mockResolvedValue(new Response('<html></html>'));
  expect((await api.finalizeSubmission('id')).error).toMatch(/JSON/);
  expect(transport).toHaveBeenCalledTimes(1);
});

it('binds receipt verification to the exact handoff and digest', async () => {
  const handoff = { id: 'job', package_sha256: 'a'.repeat(64), state: 'needs_review' };
  transport.mockResolvedValue(json({ detail: 'Receipt mismatch' }, 409));
  const result = await api.recordReceipt('s', handoff, 'receipt-1');
  expect(result.error).toBe('Receipt mismatch');
  expect(transport).toHaveBeenCalledTimes(1);
  const [url, opts] = transport.mock.calls[0];
  expect(url).toContain('/s/receipt?verify=true');
  expect(JSON.parse(String(opts?.body))).toEqual({
    handoff_id: 'job',
    package_sha256: handoff.package_sha256,
    reference: 'receipt-1',
  });
});

it('prevents silent overwrites of a stale proposal', async () => {
  transport.mockResolvedValue(json({ detail: 'Stale version' }, 409));
  expect((await api.saveSections('s', 5, { title: 'test' })).error).toBe('Stale version');
  expect(transport.mock.calls[0][0]).toContain('/s/sections?version=5');
  expect(transport).toHaveBeenCalledTimes(1);
});

it('refuses to download a JSON error as an approved archive', async () => {
  transport.mockResolvedValue(json({ status: 'failed' }));
  api.setToken('synthetic');
  await expect(api.exportPackage('s', 'a'.repeat(64))).rejects.toThrow(/blocked/);
});
