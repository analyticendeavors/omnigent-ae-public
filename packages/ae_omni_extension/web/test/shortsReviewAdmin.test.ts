// The Shorts review's Admin Center adapter (2026-12-19, fix round 1): one stream read in base64 parts under the
// bridge's cap, restarted once when the stream changes between parts, and a save refusal too large for the bridge
// read as a stale 409.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { describe, expect, it, vi } from "vitest";
import { AeRequestError } from "../src/api";
import { adminReviewAdapter } from "../src/shortsReview/admin";
import { streamView } from "./fixtures/shortsReview";

const PART = 24_000;

function partsOf(body: unknown, rev: number, sha: string): { part: number; parts: number; rev: number; sha256: string; data: string }[] {
  const bytes = new TextEncoder().encode(JSON.stringify(body));
  let raw = "";
  for (const byte of bytes) raw += String.fromCharCode(byte);
  const text = btoa(raw);
  const parts = Math.max(1, Math.ceil(text.length / PART));
  return Array.from({ length: parts }, (_, part) => ({ part, parts, rev, sha256: sha, data: text.slice(part * PART, (part + 1) * PART) }));
}

function contextWith(request: (call: { method: string; path: string }) => unknown): ExtensionContext {
  return { server: { request: vi.fn(async (call: { method: string; path: string }) => request(call)) }, navigation: { openExternal: vi.fn() } } as unknown as ExtensionContext;
}

/** A stream long enough to need several parts, with text past ASCII. */
function longView() {
  const view = streamView();
  for (const clip of view.packet.clips) clip.description = "Une description, très longue. ".repeat(900);
  return view;
}

describe("the Admin Center reads one stream in parts", () => {
  it("joins the parts to the whole answer", async () => {
    const view = longView();
    const parts = partsOf(view, view.rev, "a");
    expect(parts.length).toBeGreaterThan(1);
    const seen: string[] = [];
    const adapter = adminReviewAdapter(
      contextWith(({ path }) => {
        seen.push(path);
        return { ok: true, status: 200, body: parts[Number(path.split("/").pop())] };
      }),
    );
    expect(await adapter.read(view.video)).toEqual(view);
    expect(seen[0]).toBe(`/v1/ae/shorts-review/${view.video}/part/0`);
    expect(seen).toHaveLength(parts.length);
  });

  it("starts again once when the stream changes between parts", async () => {
    const before = longView();
    const after = longView();
    after.rev = before.rev + 1;
    const old = partsOf(before, before.rev, "a");
    const fresh = partsOf(after, after.rev, "b");
    let reads = 0;
    const adapter = adminReviewAdapter(
      contextWith(({ path }) => {
        reads++;
        const n = Number(path.split("/").pop());
        return { ok: true, status: 200, body: reads === 1 ? old[n] : fresh[n] };
      }),
    );
    expect((await adapter.read(before.video)) as { rev: number }).toMatchObject({ rev: after.rev });
  });

  it("reads the card turned off from the first part", async () => {
    const adapter = adminReviewAdapter(contextWith(() => ({ ok: true, status: 200, body: { off: true, card: "shorts_review" } })));
    expect(await adapter.read("L1u1lLLrd9s")).toEqual({ off: true });
  });

  it("reads a save refusal too large for the bridge as a stale 409", async () => {
    const context = {
      server: {
        request: vi.fn(async () => {
          throw Object.assign(new Error("Host response exceeds the limit"), { code: "ResponseTooLarge" });
        }),
      },
      navigation: { openExternal: vi.fn() },
    } as unknown as ExtensionContext;
    const adapter = adminReviewAdapter(context);
    const failure = await adapter.decide("L1u1lLLrd9s", 7, { host: "reid" }).catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(AeRequestError);
    expect(adapter.status(failure)).toBe(409);
    expect(adapter.staleState(failure)).toBeNull();
  });
});
