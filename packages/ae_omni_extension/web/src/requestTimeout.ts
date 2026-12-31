// One server answer's time limit, shared by the Social composer and editor (2026-12-04: moved
// out of socialComposer.ts so the editor's draft-request poll uses it without importing a
// component module).

/** How long the composer waits for one server answer. The extension's server.request has no
 *  timeout of its own, and a hung call would keep the composer (and the view) busy forever. */
export const REQUEST_TIMEOUT_MS = 60_000;

/** The error a request that took too long rejects with. */
export class RequestTimeout extends Error {
  constructor() {
    super(`The server did not answer in ${REQUEST_TIMEOUT_MS / 1000} seconds. Try again.`);
    this.name = "RequestTimeout";
  }
}

/** What a person reads when a change of theirs got no answer: it may have landed. */
export const maybeDone = (what: string): string => `The server did not answer, so this may or may not have gone through (${what}). Reload the page to see.`;

/** *request*, or a RequestTimeout after REQUEST_TIMEOUT_MS. The request itself is not stopped
 *  (the bridge has no abort), so the server may still finish it. */
export function withTimeout<T>(request: Promise<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new RequestTimeout()), REQUEST_TIMEOUT_MS);
    request.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (error: unknown) => {
        clearTimeout(timer);
        reject(error);
      },
    );
  });
}
