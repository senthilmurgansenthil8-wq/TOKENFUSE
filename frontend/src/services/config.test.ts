import { describe, expect, it } from 'vitest';
import { resolveMockDataMode } from './config';

describe('resolveMockDataMode', () => {
  it('forces live API mode in production even with saved demo preference', () => {
    expect(resolveMockDataMode(true, true, true)).toBe(false);
  });

  it('preserves demo preference outside production', () => {
    expect(resolveMockDataMode(false, true, false)).toBe(true);
  });
});
