import { expect, it } from 'vitest';
import api from '../../lib/api';
import { json, transport } from '../transport';

it('distinguishes successful empty discovery from a source outage', async () => {
  transport.mockResolvedValueOnce(json({ success: true, found: 0 }));
  transport.mockResolvedValueOnce(json({ success: false, found: 0, error: 'Outage' }));
  expect((await api.triggerSync('sam')).data.found).toBe(0);
  expect((await api.triggerSync('sam')).error).toBe('Outage');
  expect(transport).toHaveBeenCalledTimes(2);
  expect(JSON.parse(String(transport.mock.calls[0][1]?.body))).toEqual({ connector_name: 'sam' });
});

it.each(['partial', 'failed'])('shows %s discovery errors without reissuing sync', async (state) => {
  transport.mockResolvedValue(json({ success: false, status: state, message: 'Check source' }));
  expect((await api.triggerSync('sam')).error).toBe('Check source');
  expect(transport).toHaveBeenCalledTimes(1);
});

it('preserves filter values and pagination across the API envelope', async () => {
  const data = [{ external_ref: 'N1' }, { external_ref: 'N2' }];
  transport.mockResolvedValue(json({ data, total: 20 }));
  const result = await api.getOpportunities({ search: 'R&D', page: 2, min_fit_score: 0 });
  const query = new URL(String(transport.mock.calls[0][0]), 'https://example.invalid').searchParams;
  expect(query.get('search')).toBe('R&D');
  expect(query.get('page')).toBe('2');
  expect(query.get('min_fit_score')).toBe('0');
  expect(result.data).toEqual(data);
  expect(result.total).toBe(20);
});
