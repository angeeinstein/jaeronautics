/**
 * The two-step confirm for actions that cannot be undone (deactivate, erase,
 * reject): the first click arms the button -- it turns red and asks again --
 * the second does it. Left alone, it disarms after a few seconds.
 *
 * Between the two it takes no click for a moment, so a double click or a held
 * key does not confirm -- a moment scaled to the weight of the action
 * (``weight``): short for what one does every day, longer for what is done a
 * few times a year and reaches many people or cannot be taken back. A fill
 * across the button shows when it is ready; without motion, it stays dimmed
 * until then.
 */
import { Button, type ButtonProps, VisuallyHidden } from '@mantine/core';
import { useReducedMotion } from '@mantine/hooks';
import { useEffect, useRef, useState } from 'react';

import classes from './ConfirmButton.module.css';

/**
 * - ``quick``: one's own things, done often (a stay of one's own, a photo).
 * - ``careful``: somebody else, or money (rejecting, removing a member, a refund).
 * - ``serious``: many people or the whole portal (a mailing to more than a
 *   handful, publishing a legal text, a fee, going back to an earlier version).
 */
export type ConfirmWeight = 'quick' | 'careful' | 'serious';

const TIMING: Record<ConfirmWeight, { readyMs: number; armedMs: number }> = {
  quick: { readyMs: 600, armedMs: 5000 },
  careful: { readyMs: 2000, armedMs: 6000 },
  serious: { readyMs: 5000, armedMs: 7000 },
};

/** The weight of a message to ``people`` recipients: a handful is careful, more is serious. */
export function weightForRecipients(people: number | null | undefined): ConfirmWeight {
  return (people ?? 0) > 5 ? 'serious' : 'careful';
}

/**
 * Multiplies every wait. The unit tests set it to 0 (src/test/setup.ts), so a
 * second click there confirms at once; the wait itself has its own tests.
 */
export const confirmTiming = { scale: 1 };

type Phase = 'idle' | 'waiting' | 'armed';

interface ConfirmButtonProps extends Omit<ButtonProps, 'onClick' | 'children'> {
  children: string;
  /** What the armed button says, e.g. "Yes, erase". */
  confirmLabel: string;
  onConfirm: () => void;
  /** How long it takes no click after arming, and how long it then stays armed. */
  weight?: ConfirmWeight;
}

export function ConfirmButton({
  children,
  confirmLabel,
  onConfirm,
  weight = 'quick',
  className,
  variant,
  ...rest
}: ConfirmButtonProps) {
  const [phase, setPhase] = useState<Phase>('idle');
  const timers = useRef<number[]>([]);
  const reduceMotion = useReducedMotion();
  const readyMs = TIMING[weight].readyMs * confirmTiming.scale;
  const armedMs = TIMING[weight].armedMs * (confirmTiming.scale || 1);

  function clearTimers() {
    timers.current.forEach((timer) => {
      window.clearTimeout(timer);
    });
    timers.current = [];
  }

  useEffect(() => clearTimers, []);

  function disarm() {
    clearTimers();
    setPhase('idle');
  }

  function click() {
    if (phase === 'waiting') return;
    if (phase === 'armed') {
      disarm();
      onConfirm();
      return;
    }
    clearTimers();
    if (readyMs <= 0) {
      setPhase('armed');
    } else {
      setPhase('waiting');
      timers.current.push(
        window.setTimeout(() => {
          setPhase('armed');
        }, readyMs),
      );
    }
    timers.current.push(window.setTimeout(disarm, readyMs + armedMs));
  }

  const waiting = phase === 'waiting';
  return (
    <Button
      color="red"
      {...rest}
      // A page's own look while idle; armed, always the filled red one, so it is seen to be armed.
      variant={phase === 'idle' ? (variant ?? 'outline') : 'filled'}
      onClick={click}
      onKeyDown={(event) => {
        // A held key repeats: only a fresh press counts, or holding Enter would confirm.
        if (event.repeat) event.preventDefault();
      }}
      onBlur={disarm}
      aria-live="polite"
      // Not the disabled attribute: a disabled button loses the focus, and losing it disarms.
      aria-disabled={waiting || undefined}
      data-armed={phase === 'armed' || undefined}
      data-waiting={waiting || undefined}
      className={[classes.root, className].filter(Boolean).join(' ')}
    >
      {waiting && !reduceMotion ? (
        <span className={classes.fill} style={{ animationDuration: `${String(readyMs)}ms` }} aria-hidden />
      ) : null}
      <span className={classes.label}>
        {phase === 'idle' ? children : confirmLabel}
        {/* Said while it takes no click; gone once ready, which the live region announces. */}
        {waiting ? <VisuallyHidden> (ready in a moment)</VisuallyHidden> : null}
      </span>
    </Button>
  );
}
