// The store of the open streams (livestreams/detailStore.ts). Invented data.
import { expect, it, vi } from "vitest";
import { createDetailStore } from "../src/livestreams/detailStore";

const stream = (guest: string, status: string) => ({ key: "ae-2027-01-07", guest, steps: [{ id: "host", label: "Host", status }] });

it("updates the list row by a fresh read when a save's answer is dropped for another guest", async () => {
  let answer: (detail: unknown) => void = () => undefined;
  const slot = vi.fn(async () => stream("New guest", "done"));
  const row = vi.fn();
  const source = { slot, set: () => new Promise((resolve) => (answer = resolve)), describe: String };
  const store = createDetailStore(source as never, { row, off: vi.fn(), changed: vi.fn() } as never);
  store.read("ae-2027-01-07");
  await vi.waitFor(() => expect(row).toHaveBeenCalledTimes(1));
  const save = store.write("ae-2027-01-07", "host" as never, "done" as never)!;
  store.rows([stream("Old guest", "todo")] as never);
  answer(stream("Old guest", "done"));
  expect(await save).toMatchObject({ kind: "saved" });
  await vi.waitFor(() => expect(row).toHaveBeenCalledTimes(2));
  expect(slot).toHaveBeenCalledTimes(2);
  expect(row.mock.calls[1]![0]).toMatchObject({ guest: "New guest", steps: [{ status: "done" }] });
});
