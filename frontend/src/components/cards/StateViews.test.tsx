import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ErrorState } from './StateViews';

describe('ErrorState retry behavior', () => {
  it('invokes onRetry and displays loading state when isRetrying is true', () => {
    const onRetry = vi.fn();
    const { rerender } = render(
      <ErrorState title="Loop detection API unavailable" onRetry={onRetry} isRetrying={false} />,
    );

    const btn = screen.getByRole('button', { name: /Retry Request/i }) as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    fireEvent.click(btn);
    expect(onRetry).toHaveBeenCalledTimes(1);

    rerender(
      <ErrorState title="Loop detection API unavailable" onRetry={onRetry} isRetrying={true} />,
    );
    const retryingBtn = screen.getByRole('button', { name: /Retrying/i }) as HTMLButtonElement;
    expect(retryingBtn.disabled).toBe(true);
  });
});
