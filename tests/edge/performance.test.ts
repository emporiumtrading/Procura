import { expect, it, vi } from 'vitest';
import api from '../../lib/api';
import { json, transport } from '../transport';

it('bounds a stalled filing and releases the request timer', async () => {
  vi.useFakeTimers();
  transport.mockImplementation(
    (_, options) =>
      new Promise<Response>((_, reject) => {
        options?.signal?.addEventListener('abort', () => {
          reject(Object.assign(new Error('deadline'), { name: 'AbortError' }));
        });
      })
  );
  const request = api.finalizeSubmission('s');
  await vi.advanceTimersByTimeAsync(30000);
  expect((await request).error).toMatch(/timeout/);
  expect(transport).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});

it('preserves response identity across 100 concurrent reads without leftover timers', async () => {
  vi.useFakeTimers();
  transport.mockImplementation(async (url) => json({ id: String(url).split('/').pop() }));
  const ids = Array.from({ length: 100 }, (_, i) => String(i));
  const rows = await Promise.all(ids.map((id) => api.getSubmission(id)));
  expect(rows.map((row) => row.data?.id)).toEqual(ids);
  expect(transport).toHaveBeenCalledTimes(ids.length);
  expect(vi.getTimerCount()).toBe(0);
});

it('keeps the filing deadline active while reading the response body', async () => {
  vi.useFakeTimers();
  transport.mockImplementation(async (_, options) => {
    const response = json({});
    response.json = () =>
      new Promise((_, reject) => {
        options?.signal?.addEventListener('abort', () => {
          reject(Object.assign(new Error('body deadline'), { name: 'AbortError' }));
        });
      });
    return response;
  });
  const request = api.finalizeSubmission('s');
  await vi.advanceTimersByTimeAsync(30000);
  expect((await request).error).toMatch(/timeout/);
  expect(transport).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});
