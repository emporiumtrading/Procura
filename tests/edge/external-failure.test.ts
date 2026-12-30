import { expect, it } from 'vitest';
import api from '../../lib/api';
import { json, transport } from '../transport';

it.each([400, 401, 403, 409, 429, 500, 502, 503, 504])(
  'does not replay a filing after HTTP %i',
  async (status) => {
    transport.mockResolvedValue(json({ detail: 'Unavailable' }, status));
    expect((await api.finalizeSubmission('s')).error).toBeTruthy();
    expect(transport).toHaveBeenCalledTimes(1);
  }
);

it.each(['AbortError', 'TypeError'])('never retries a write after %s', async (name) => {
  transport.mockRejectedValue(Object.assign(new Error('offline'), { name }));
  expect((await api.finalizeSubmission('s')).error).toBeTruthy();
  expect(transport).toHaveBeenCalledTimes(1);
});

it('surfaces a failed operation even on a 200 response', async () => {
  transport.mockResolvedValue(json({ status: 'failed', error: 'Reconcile' }));
  expect((await api.finalizeSubmission('s')).error).toBe('Reconcile');
});

it('distinguishes simulation from confirmation', async () => {
  transport.mockResolvedValue(json({ status: 'simulated' }));
  expect((await api.finalizeSubmission('s', true)).data?.status).toBe('simulated');
  expect(transport.mock.calls[0][0]).toContain('dry_run=true');
});
