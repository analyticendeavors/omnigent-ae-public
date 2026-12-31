// One queue in front of `context.server.request` (2026-12-21). The host lets an extension have
// 32 requests in flight and answers the 33rd "Busy" (Too many extension host requests); the
// Admin Center's first load peaks at 27, so a click during a slow first load was refused.
// Background reads stop at 20 in flight; what a person asked for may use up to 28, leaving 4 of
// the host's 32 for its own methods. A request that waits has not called the SDK yet, so its
// 10 second limit starts only when it is sent.
import { ExtensionApiError, type ExtensionContext, type ExtensionServerRequest } from "@omnigent/extension-sdk";

export const BACKGROUND_LIMIT = 20;
export const PERSON_LIMIT = 28;
/** A request sent this soon after a pointer or key event counts as a click's. */
export const CLICK_WINDOW_MS = 1500;
/** The wait before a Busy GET is tried once more. */
export const BUSY_RETRY_MS = 400;

type Response = Awaited<ReturnType<ExtensionContext["server"]["request"]>>;

interface Waiting {
  options: ExtensionServerRequest;
  person: boolean;
  retried?: boolean;
  resolve: (value: Response) => void;
  reject: (error: unknown) => void;
}

export interface RequestQueue {
  request: ExtensionContext["server"]["request"];
  /** Drops every waiting request with a Cancelled error and removes the listeners and timers. */
  dispose(): void;
}

function lastEventClock(): { at: () => number; stop: () => void } {
  let last = -Infinity;
  const mark = () => {
    last = Date.now();
  };
  const events = ["pointerdown", "keydown"] as const;
  if (typeof document !== "undefined") for (const name of events) document.addEventListener(name, mark, true);
  return {
    at: () => last,
    stop: () => {
      if (typeof document !== "undefined") for (const name of events) document.removeEventListener(name, mark, true);
    },
  };
}

/** The queue over *send* (the SDK's own request). A person's request: any POST or PATCH, or a GET
 *  sent within CLICK_WINDOW_MS of a pointer or key event (an automatic poll that happens to fire
 *  just after a click is counted as the click's; that only lets it use the 8 extra slots). */
export function createRequestQueue(send: ExtensionContext["server"]["request"]): RequestQueue {
  const clock = lastEventClock();
  const waiting: Waiting[] = [];
  const timers = new Map<ReturnType<typeof setTimeout>, Waiting>();
  let running = 0;
  let disposed = false;

  const cancelled = () => new ExtensionApiError("Cancelled", "The page was closed before the request was sent");

  const pump = () => {
    // A person's request is served first, up to PERSON_LIMIT; background reads only below
    // BACKGROUND_LIMIT. Each group keeps arrival order.
    while (!disposed) {
      const person = waiting.findIndex((w) => w.person);
      const background = waiting.findIndex((w) => !w.person);
      let index = -1;
      if (person !== -1 && running < PERSON_LIMIT) index = person;
      else if (background !== -1 && running < BACKGROUND_LIMIT) index = background;
      if (index === -1) return;
      start(waiting.splice(index, 1)[0]);
    }
  };

  const start = (item: Waiting) => {
    running++;
    let answer: Promise<Response>;
    try {
      answer = send(item.options);
    } catch (error) {
      answer = Promise.reject(error);
    }
    answer.then(
      (value) => {
        running--;
        item.resolve(value);
        pump();
      },
      (error: unknown) => {
        running--;
        const busy = error instanceof ExtensionApiError && error.code === "Busy";
        if (busy && !item.retried && item.options.method === "GET" && !disposed) {
          // One more try after a moment, for a GET only; it waits for a slot like any request.
          const timer = setTimeout(() => {
            timers.delete(timer);
            waiting.unshift({ ...item, retried: true });
            pump();
          }, BUSY_RETRY_MS);
          timers.set(timer, item);
        } else {
          item.reject(error);
        }
        pump();
      },
    );
  };

  return {
    request(options) {
      if (disposed) return Promise.reject(cancelled());
      const person = options.method !== "GET" || Date.now() - clock.at() <= CLICK_WINDOW_MS;
      return new Promise<Response>((resolve, reject) => {
        waiting.push({ options, person, resolve, reject });
        pump();
      });
    },
    dispose() {
      disposed = true;
      clock.stop();
      for (const [timer, item] of timers) {
        clearTimeout(timer);
        item.reject(cancelled());
      }
      timers.clear();
      for (const item of waiting.splice(0)) item.reject(cancelled());
    },
  };
}

/** *context* with its `server.request` going through a queue. */
export function queuedContext(context: ExtensionContext): { context: ExtensionContext; queue: RequestQueue } {
  const queue = createRequestQueue((options) => context.server.request(options));
  return { context: { ...context, server: { ...context.server, request: queue.request } }, queue };
}
