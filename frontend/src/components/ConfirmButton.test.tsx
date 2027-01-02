import { act, fireEvent, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { renderPage } from '../test/render';
import { ConfirmButton, type ConfirmWeight, confirmTiming, weightForRecipients } from './ConfirmButton';

afterEach(() => {
  vi.useRealTimers();
  confirmTiming.scale = 0;
});

function erase(weight?: ConfirmWeight) {
  const onConfirm = vi.fn();
  renderPage(
    <ConfirmButton confirmLabel="Yes, erase" onConfirm={onConfirm} weight={weight}>
      Erase
    </ConfirmButton>,
  );
  return onConfirm;
}

function wait(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

describe('the two-step confirm', () => {
  it('asks again first, and only the second click does it', () => {
    const onConfirm = erase();

    fireEvent.click(screen.getByRole('button', { name: 'Erase' }));
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /^Yes, erase/ }));

    expect(onConfirm).toHaveBeenCalledOnce();
    expect(screen.getByRole('button', { name: 'Erase' })).toBeInTheDocument();
  });
});

describe('the moment it takes no click', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    confirmTiming.scale = 1;
  });

  it('a double click does not confirm', () => {
    const onConfirm = erase();

    fireEvent.click(screen.getByRole('button', { name: 'Erase' }));
    fireEvent.click(screen.getByRole('button', { name: /^Yes, erase/ }));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: /^Yes, erase/ })).toHaveAttribute('aria-disabled', 'true');

    wait(600);
    fireEvent.click(screen.getByRole('button', { name: /^Yes, erase/ }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it.each([
    ['quick', 600],
    ['careful', 2000],
    ['serious', 5000],
  ] as const)('%s: ready after %i ms', (weight, readyMs) => {
    const onConfirm = erase(weight);

    fireEvent.click(screen.getByRole('button', { name: 'Erase' }));
    wait(readyMs - 50);
    fireEvent.click(screen.getByRole('button', { name: /^Yes, erase/ }));
    expect(onConfirm).not.toHaveBeenCalled();

    wait(50);
    expect(screen.getByRole('button', { name: /^Yes, erase/ })).not.toHaveAttribute('aria-disabled');
    fireEvent.click(screen.getByRole('button', { name: /^Yes, erase/ }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it.each([
    ['quick', 5600],
    ['careful', 8000],
    ['serious', 12000],
  ] as const)('%s: disarms by itself %i ms after the first click', (weight, afterMs) => {
    const onConfirm = erase(weight);

    fireEvent.click(screen.getByRole('button', { name: 'Erase' }));
    wait(afterMs - 100);
    expect(screen.getByRole('button', { name: /^Yes, erase/ })).toBeInTheDocument();
    wait(100);
    fireEvent.click(screen.getByRole('button', { name: 'Erase' }));

    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('a held key does not confirm: its repeats are not clicks', () => {
    erase();

    fireEvent.click(screen.getByRole('button', { name: 'Erase' }));
    wait(600);
    const button = screen.getByRole('button', { name: /^Yes, erase/ });
    const repeat = fireEvent.keyDown(button, { key: 'Enter', repeat: true });
    const fresh = fireEvent.keyDown(button, { key: 'Enter' });

    expect(repeat).toBe(false); // default prevented: no click from it
    expect(fresh).toBe(true);
  });

  it('shows the wait as a fill across the button', () => {
    erase('careful');

    fireEvent.click(screen.getByRole('button', { name: 'Erase' }));
    const button = screen.getByRole('button', { name: /^Yes, erase/ });
    expect(button.querySelector('[style*="animation-duration: 2000ms"]')).not.toBeNull();
    wait(2000);
    expect(button.querySelector('[style*="animation-duration"]')).toBeNull();
  });
});

describe('the weight of a message', () => {
  it('a handful is careful, more is serious', () => {
    expect(weightForRecipients(1)).toBe('careful');
    expect(weightForRecipients(5)).toBe('careful');
    expect(weightForRecipients(6)).toBe('serious');
    expect(weightForRecipients(null)).toBe('careful');
  });
});
