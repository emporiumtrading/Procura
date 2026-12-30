import { afterEach, beforeEach, vi } from 'vitest';
import api from '../lib/api';

export const transport = vi.fn<typeof fetch>();

beforeEach(() => {
  transport.mockReset();
  vi.stubGlobal('fetch', transport);
});

afterEach(() => {
  api.clearToken();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

export function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}
