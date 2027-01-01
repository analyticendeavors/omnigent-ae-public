// Reads of one answer, one at a time (2026-12-31): a poll that comes while a read runs is left out, and an answer that
// started before a change of ours is thrown away and read again. The time limit is the read's own (withTimeout).

export interface OneRead {
  /** A poll: nothing while a read runs. */
  poll(): void;
  /** What is on its way is old by now: drop it, and read again. */
  renew(): void;
  stop(): void;
}

export function oneRead<T>(read: () => Promise<T>, land: (value: T) => void, fail: (error: unknown) => void): OneRead {
  let running = false;
  let again = false;
  let turn = 0;
  const run = (): void => {
    running = true;
    again = false;
    const mine = turn;
    const done = (then: () => void): void => {
      running = false;
      if (mine === turn) then();
      if (again && !running) run();
    };
    read().then(
      (value) => done(() => land(value)),
      (error: unknown) => done(() => fail(error)),
    );
  };
  return {
    poll: () => {
      if (!running) run();
    },
    renew: () => {
      turn++;
      if (running) again = true;
      else run();
    },
    stop: () => {
      turn++;
      again = false;
    },
  };
}
