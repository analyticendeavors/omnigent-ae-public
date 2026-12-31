// Settings typed on the Services tab (2026-11-07, card setup PR 2; in two halves since 2026-12-23): an input per kind, one Save
// that posts only the changed fields with the revision, Clear, the 409 redraw, the 422 text.
import type { ExtensionContext } from "@omnigent/extension-sdk";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type CardField, type CardsAnswer, getCards, resetCardState, setCards } from "../src/cardState";
import { NOTHING_SET, NOTHING_TO_TYPE, setupWords } from "../src/cardSetup";
import { CHECK_AFTER_MS, type OpenCardsPanel, openCardsPanel } from "../src/cardsPanel";

const field = (env: string, kind: CardField["kind"], over: Partial<CardField> = {}): CardField => ({
  label: `Label of ${env}`,
  env,
  kind,
  hint: "A plain hint.",
  env_only: false,
  status: "missing",
  editable: true,
  source: "missing",
  host: false,
  default: null,
  saved_by: null,
  saved_at: null,
  value: null,
  count: null,
  unit: null,
  ...over,
});

function answer(fields: CardField[], over: Partial<CardsAnswer> = {}): CardsAnswer {
  return {
    revision: 4,
    state_ok: true,
    cards: [
      {
        id: "deploys",
        name: "Name deploys",
        group: "ship",
        description: "About deploys",
        sources: [],
        on: true,
        default_on: true,
        changed_by: null,
        changed_at: null,
        fields,
      },
    ],
    ...over,
  };
}

const FIELDS = (): CardField[] => [
  field("T_TEXT", "text"),
  field("T_LIST", "list"),
  field("T_NUM", "number", { default: "0.18", source: "default" }),
  field("T_DATE", "date"),
  field("T_BOOL", "bool"),
];

function context(request: ReturnType<typeof vi.fn>) {
  return {
    server: { request },
    storage: { user: { get: vi.fn().mockResolvedValue(undefined), set: vi.fn().mockResolvedValue(undefined) } },
    navigation: { openExternal: vi.fn().mockResolvedValue(undefined) },
  } as unknown as ExtensionContext;
}

const opened: OpenCardsPanel[] = [];
function open(request: ReturnType<typeof vi.fn> = vi.fn()) {
  const panel = openCardsPanel(context(request), { into: document.body, focus: "deploys" });
  opened.push(panel);
  return panel;
}
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const input = (env: string) => document.querySelector<HTMLInputElement>(`[data-env="${env}"]`)!;
const save = () => document.querySelector<HTMLButtonElement>(".ae-card-save")!;
function type(env: string, value: string) {
  const node = input(env);
  node.value = value;
  node.dispatchEvent(new Event("input", { bubbles: true }));
}

beforeEach(() => {
  resetCardState();
  document.body.replaceChildren();
});
afterEach(() => {
  for (const panel of opened.splice(0)) panel.close();
  document.body.replaceChildren();
});

describe("settings typed in the Cards panel", () => {
  it("shows an input for each kind", () => {
    setCards(answer(FIELDS()));
    open();
    expect(input("T_TEXT").tagName).toBe("INPUT");
    expect(input("T_TEXT").type).toBe("text");
    expect(input("T_LIST").tagName).toBe("TEXTAREA");
    expect(input("T_NUM").type).toBe("number");
    expect(input("T_DATE").type).toBe("date");
    expect(input("T_BOOL").type).toBe("checkbox");
    expect(input("T_NUM").placeholder).toBe("0.18");
  });

  it("saves only the changed fields, with the revision, and clears the draft", async () => {
    setCards(answer(FIELDS()));
    const next = answer(
      [field("T_TEXT", "text", { source: "saved", value: "abc", status: "set", saved_by: "owner@example.com", saved_at: "2026-11-07T10:00:00Z" }), ...FIELDS().slice(1)],
      { revision: 5 },
    );
    const request = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, body: answer(FIELDS()) })
      .mockResolvedValue({ ok: true, status: 200, body: next });
    open(request);
    await flush();
    expect(save().disabled).toBe(true);
    type("T_TEXT", "abc");
    type("T_BOOL", "x");
    input("T_BOOL").checked = true;
    input("T_BOOL").dispatchEvent(new Event("change", { bubbles: true }));
    expect(save().disabled).toBe(false);
    save().click();
    await flush();
    expect(request).toHaveBeenLastCalledWith({
      method: "POST",
      path: "/v1/ae/cards/settings",
      body: { id: "deploys", values: { T_TEXT: "abc", T_BOOL: "1" }, revision: 4 },
    });
    expect(getCards()!.revision).toBe(5);
    expect(document.querySelector('[data-field="T_TEXT"]')!.textContent).toContain(
      "Saved by owner@example.com on",
    );
  });

  it("sends null for a field emptied, and Clear sends null for a saved value", async () => {
    const saved = [field("T_TEXT", "text", { source: "saved", value: "abc", status: "set", saved_by: "a@example.com" })];
    setCards(answer(saved));
    const request = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, body: answer(saved) })
      .mockResolvedValue({ ok: true, status: 200, body: answer([field("T_TEXT", "text")], { revision: 5 }) });
    open(request);
    await flush();
    document.querySelector<HTMLButtonElement>(".ae-card-clear")!.click();
    await flush();
    expect(request).toHaveBeenLastCalledWith({
      method: "POST",
      path: "/v1/ae/cards/settings",
      body: { id: "deploys", values: { T_TEXT: null }, revision: 4 },
    });
    expect(input("T_TEXT").value).toBe("");
    expect(document.querySelector(".ae-card-clear")).toBeNull();
  });

  it("shows a 422 next to the field it names and keeps what was typed", async () => {
    setCards(answer(FIELDS()));
    const request = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, body: answer(FIELDS()) })
      .mockResolvedValue({
        ok: false,
        status: 422,
        body: { error: { code: "invalid_setting", message: "T_TEXT must be a plain number" } },
      });
    open(request);
    await flush();
    type("T_TEXT", "abc");
    save().click();
    await flush();
    const error = document.querySelector<HTMLElement>('[data-field="T_TEXT"] .ae-card-error')!;
    expect(error.hidden).toBe(false);
    expect(error.textContent).toContain("must be a plain number");
    expect(input("T_TEXT").value).toBe("abc");
    type("T_TEXT", "abcd");
    expect(error.hidden).toBe(true);
  });

  it("redraws from a 409 conflict and keeps what was typed", async () => {
    setCards(answer(FIELDS()));
    const current = answer([field("T_TEXT", "text", { source: "saved", value: "elsewhere", status: "set" }), ...FIELDS().slice(1)], { revision: 9 });
    const request = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, body: answer(FIELDS()) })
      .mockResolvedValue({ ok: false, status: 409, body: { error: { code: "cards_changed_elsewhere", message: "m", current } } });
    open(request);
    await flush();
    type("T_DATE", "2026-01-02");
    save().click();
    await flush();
    expect(getCards()!.revision).toBe(9);
    expect(document.querySelector('.cs-here [data-error-for=""]')!.textContent).toContain("changed elsewhere");
    expect(input("T_TEXT").value).toBe("elsewhere");
    expect(input("T_DATE").value).toBe("2026-01-02");
  });

  it("shows an environment-set field read only, a count for a prefix and the host note", () => {
    setCards(
      answer([
        field("T_ENV", "text", { source: "env", status: "set" }),
        field("T_TOKEN_", "secret", { editable: false, env_only: true, source: "env", status: "set", count: 3, unit: "account" }),
        field("T_ONE_", "secret", { editable: false, env_only: true, source: "env", status: "set", count: 1, unit: "capacity" }),
        field("T_HOST", "text", { editable: false, host: true }),
        field("T_PRICE", "text", { editable: false, source: "default", default: "https://api.example.test" }),
      ]),
    );
    open();
    expect(document.querySelector('[data-env="T_ENV"]')).toBeNull();
    const text = (env: string) => document.querySelector(`[data-field="${env}"]`)!.textContent;
    expect(document.querySelector('.cs-server [data-field="T_ENV"]')!.getAttribute("data-status")).toBe("set");
    expect(text("T_ENV")).toContain("Label of T_ENV is set");
    expect(text("T_TOKEN_")).toContain("for 3 accounts");
    expect(text("T_ONE_")).toContain("for 1 capacity");
    expect(text("T_HOST")).toContain("Set on the host, in config/host.env");
    expect(text("T_PRICE")).toContain("Default: https://api.example.test");
    expect(document.querySelector<HTMLElement>(".cs-here")!.hidden).toBe(true);
  });

  it("disables every input and Save when the saved card file cannot be read", () => {
    setCards(answer(FIELDS(), { state_ok: false }));
    open();
    for (const env of ["T_TEXT", "T_LIST", "T_NUM", "T_DATE", "T_BOOL"]) expect(input(env).disabled).toBe(true);
    expect(save().disabled).toBe(true);
    expect(document.body.textContent).toContain("Saving is paused");
  });

  it("gives every control and every field a label or hint", () => {
    setCards(answer(FIELDS()));
    open();
    for (const env of ["T_TEXT", "T_LIST", "T_NUM", "T_DATE", "T_BOOL"]) {
      expect(input(env).getAttribute("aria-label")).toBe(`Label of ${env}`);
      // Written out, not behind a button.
      expect(document.getElementById(input(env).getAttribute("aria-describedby")!.split(" ")[0]!)!.textContent).toContain("A plain hint.");
    }
    expect(save().textContent).toBe("Save");
    expect(save().title).not.toBe("");
  });

  const summary = () => document.querySelector(".cs-sum")!.textContent;
  const ok = (body: unknown) => ({ ok: true, status: 200, body });
  const envField = (env: string, over: Partial<CardField> = {}) => field(env, "text", { source: "env", status: "set", ...over });

  it("puts what can be typed in one half and the rest in the other, and sums both up in one sentence", () => {
    setCards(answer([envField("A"), envField("B"), field("C", "number", { source: "default", default: "6" }), field("D", "list"), field("E", "text", { source: "saved", value: "x", status: "set" })]));
    open();
    const envs = (half: string) => [...document.querySelectorAll<HTMLElement>(`${half} [data-field]`)].map((n) => n.dataset.field);
    expect(envs(".cs-here")).toEqual(["C", "D", "E"]);
    expect(envs(".cs-server")).toEqual(["A", "B"]);
    expect(summary()).toBe("2 of 5 are set on the server, 1 is saved here, 1 uses a default, 1 is empty.");
    expect(document.querySelector<HTMLElement>(".cs-halves")!.dataset.cols).toBe("2");
    expect(document.querySelector('[data-field="C"]')!.textContent).toContain("A plain hint. Default 6. Type to change it.");
    expect(document.querySelector('[data-field="D"]')!.textContent).toContain("Not set.");
  });

  it("says in one line that nothing can be typed, and gives the server list the full width", () => {
    setCards(answer([envField("A"), envField("B")]));
    open();
    expect(summary()).toBe("Both are set on the server.");
    expect(document.querySelector<HTMLElement>(".cs-nothing")!.hidden).toBe(false);
    expect(document.querySelector(".cs-nothing")!.textContent).toBe(NOTHING_TO_TYPE);
    expect(document.querySelector<HTMLElement>(".cs-halves")!.dataset.cols).toBe("1");
  });

  it("does not say the server wins when nothing is set there, and keeps what the host reads apart from empty", () => {
    setCards(answer([field("A", "text", { editable: false }), field("B", "text", { editable: false, host: true })]));
    open();
    expect(document.querySelector(".cs-nothing")!.textContent).toBe(NOTHING_SET);
    expect(summary()).toBe("1 of 2 is empty, 1 is read on the host.");
    const status = (env: string) => document.querySelector<HTMLElement>(`[data-field="${env}"]`)!.dataset.status;
    expect([status("A"), status("B")]).toEqual(["missing", "host"]);
  });

  it("says so when a card has no field", () => {
    setCards(answer([]));
    open();
    expect(summary()).toBe("Nothing to set up.");
    expect(document.querySelector<HTMLElement>(".cs-halves")!.hidden).toBe(true);
  });

  it("names what is missing first when the card is not set up", () => {
    const row = answer([field("A", "text"), field("B", "text"), field("C", "text"), field("D", "text", { source: "default", default: "x" })]).cards[0]!;
    expect(setupWords(row, true)).toBe("Not set up: Label of A, Label of B and 1 more are empty. 1 of 4 uses a default, 3 are empty.");
    expect(setupWords({ ...row, fields: [envField("A")] }, true)).toBe("Not set up on this server. The one setting is set on the server.");
  });

  it("counts the changes not saved yet, on the row too, and stops when the old value is typed again", () => {
    setCards(answer(FIELDS()));
    open();
    const note = () => document.querySelector(".cs-save-note")!.textContent;
    const tag = () => document.querySelector('[data-chip="unsaved"]')?.textContent;
    expect(note()).toBe("");
    type("T_TEXT", "a");
    expect([note(), tag()]).toEqual(["1 change not saved yet", "1 not saved"]);
    type("T_LIST", "b");
    expect([note(), tag()]).toEqual(["2 changes not saved yet", "2 not saved"]);
    type("T_TEXT", "");
    type("T_LIST", "");
    expect([note(), tag()]).toEqual(["", undefined]);
    expect(save().disabled).toBe(true);
  });

  it("keeps the typing, the input and the focus when a read brings another value and when the row closes", () => {
    setCards(answer(FIELDS()));
    open();
    type("T_TEXT", "mine");
    const node = input("T_TEXT");
    node.focus();
    setCards(answer([field("T_TEXT", "text", { source: "saved", value: "theirs", status: "set", saved_by: "a@example.com" }), field("T_LIST", "list", { source: "env", status: "set" }), ...FIELDS().slice(2)], { revision: 5 }));
    expect(input("T_TEXT")).toBe(node);
    expect(node.value).toBe("mine");
    expect(document.activeElement).toBe(node);
    expect(document.querySelector('[data-field="T_TEXT"]')!.textContent).toContain("Saved by a@example.com");
    // The list field is the server's now: it moved to the other half.
    expect(document.querySelector('.cs-server [data-field="T_LIST"]')).not.toBeNull();
    document.querySelector<HTMLButtonElement>(".ae-card-row-head")!.click();
    document.querySelector<HTMLButtonElement>(".ae-card-row-head")!.click();
    expect(input("T_TEXT").value).toBe("mine");
  });

  it("moves the focus to the next field when the server takes the one it was in", () => {
    setCards(answer(FIELDS()));
    open();
    input("T_TEXT").focus();
    setCards(answer([envField("T_TEXT"), ...FIELDS().slice(1)], { revision: 5 }));
    expect(document.activeElement).toBe(input("T_LIST"));
  });

  it("keeps what is typed while the save runs, and the focus when Save goes quiet", async () => {
    setCards(answer(FIELDS()));
    let release: (value: unknown) => void = () => {};
    const request = vi.fn(({ method }: { method: string }) => (method === "GET" ? Promise.resolve(ok(answer(FIELDS()))) : new Promise((resolve) => { release = resolve; })));
    open(request as never);
    await flush();
    type("T_TEXT", "one");
    save().focus();
    save().click();
    save().click();
    expect(document.querySelector(".cs-save-note")!.textContent).toBe("Saving...");
    expect(document.activeElement).toBe(save());
    expect(save().textContent).toBe("Save");
    type("T_LIST", "later");
    release(ok(answer([field("T_TEXT", "text", { source: "saved", value: "one", status: "set" }), ...FIELDS().slice(1)], { revision: 5 })));
    await flush();
    expect(request.mock.calls.filter(([c]) => c.method === "POST")).toHaveLength(1);
    expect(input("T_LIST").value).toBe("later");
    expect(document.querySelector(".cs-save-note")!.textContent).toBe("Saved. 1 change not saved yet");
  });

  it("does not call a save without an answer refused: it reads again and keeps the typing", async () => {
    setCards(answer(FIELDS()));
    let post = 0;
    const request = vi.fn(async ({ method }: { method: string }) => {
      if (method === "GET" && !post) return ok(answer(FIELDS()));
      post += 1;
      throw new Error("The connection dropped.");
    });
    open(request as never);
    await flush();
    type("T_TEXT", "abc");
    save().click();
    await flush();
    const said = document.querySelector('.cs-here [data-error-for=""]')!.textContent;
    expect(said).toContain("It is not known whether this was saved");
    expect(input("T_TEXT").value).toBe("abc");
  });

  it("reads again by itself after a save nobody answered, says so under Save, and stops with the page", async () => {
    vi.useFakeTimers();
    try {
      setCards(answer(FIELDS()));
      let down = false;
      let held = answer(FIELDS());
      const request = vi.fn(async ({ method }: { method: string }) => {
        if (method === "POST") down = true;
        if (down) throw new Error("The connection dropped.");
        return ok(held);
      });
      const panel = open(request as never);
      const reads = () => request.mock.calls.filter(([c]) => c.method === "GET").length;
      const general = () => document.querySelector<HTMLElement>('.cs-here [data-error-for=""]')!;
      const lose = async (value: string) => {
        type("T_TEXT", value);
        save().click();
        await vi.advanceTimersByTimeAsync(20);
      };
      await vi.advanceTimersByTimeAsync(0);
      await lose("abc");
      expect(general().textContent).toContain("It is not known whether this was saved");
      expect(general().textContent).toContain("The page checks again by itself.");
      let before = reads();
      await vi.advanceTimersByTimeAsync(CHECK_AFTER_MS[0]!);
      expect(reads()).toBe((before += 1));
      // Typing goes on: what the page is still checking stays said, also when the tab is left and shown again.
      type("T_NUM", "3");
      panel.leave();
      await vi.advanceTimersByTimeAsync(120_000);
      expect([reads(), general().hidden]).toEqual([before, false]);
      panel.enter();
      down = false;
      held = answer([field("T_TEXT", "text", { source: "saved", value: "abc", status: "set" }), ...FIELDS().slice(1)], { revision: 5 });
      await vi.advanceTimersByTimeAsync(CHECK_AFTER_MS[0]! + 20);
      expect([general().hidden, document.querySelector(".cs-save-note")!.textContent]).toEqual([true, "1 change not saved yet"]);
      before = reads();
      await vi.advanceTimersByTimeAsync(120_000);
      expect(reads()).toBe(before);
      await lose("def");
      before = reads();
      panel.close();
      await vi.advanceTimersByTimeAsync(120_000);
      expect(reads()).toBe(before);
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps asking while the card file cannot be read, and takes a list written back without its spaces as its own", async () => {
    vi.useFakeTimers();
    try {
      setCards(answer(FIELDS()));
      let down = false;
      let held = answer(FIELDS());
      const request = vi.fn(async ({ method }: { method: string }) => {
        if (method === "POST") down = true;
        if (down) throw new Error("The connection dropped.");
        return ok(held);
      });
      open(request as never);
      const reads = () => request.mock.calls.filter(([c]) => c.method === "GET").length;
      const general = () => document.querySelector<HTMLElement>('.cs-here [data-error-for=""]')!;
      await vi.advanceTimersByTimeAsync(0);
      type("T_TEXT", "a/b, c/d");
      save().click();
      await vi.advanceTimersByTimeAsync(20);
      // The server is back, but its card file is not: the defaults it answers say nothing about the save.
      down = false;
      held = answer(FIELDS(), { revision: 0, state_ok: false });
      await vi.advanceTimersByTimeAsync(CHECK_AFTER_MS[0]! + 20);
      expect(general().textContent).toContain("It is not known whether this was saved");
      const before = reads();
      held = answer([field("T_TEXT", "text", { source: "saved", value: "a/b,c/d", status: "set" }), ...FIELDS().slice(1)], { revision: 5 });
      await vi.advanceTimersByTimeAsync(120_000);
      expect(reads()).toBe(before + 1);
      expect([general().hidden, input("T_TEXT").value, document.querySelector(".cs-save-note")!.textContent]).toEqual([true, "a/b,c/d", ""]);
      expect([...document.querySelectorAll<HTMLElement>(".cs-other")].every((line) => line.hidden)).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps a typed value that a lost save may not have stored: another case, or a card file that cannot be read", async () => {
    vi.useFakeTimers();
    try {
      const saved = (value: string) => [field("T_TEXT", "text", { source: "saved", value, status: "set" }), ...FIELDS().slice(1)];
      setCards(answer(saved("o/r:Release")));
      let held = answer(saved("o/r:Release"));
      const request = vi.fn(async ({ method }: { method: string }) => {
        if (method === "POST") throw new Error("The connection dropped.");
        return ok(held);
      });
      open(request as never);
      const general = () => document.querySelector<HTMLElement>('.cs-here [data-error-for=""]')!;
      const count = () => document.querySelector(".cs-save-note")!.textContent;
      await vi.advanceTimersByTimeAsync(0);
      type("T_TEXT", "o/r:release");
      save().click();
      await vi.advanceTimersByTimeAsync(20);
      expect([input("T_TEXT").value, count()]).toEqual(["o/r:release", "1 change not saved yet"]);
      // The read right after the lost save answers defaults: an emptied box looks saved there, and is not.
      type("T_TEXT", "");
      held = answer(FIELDS(), { revision: 0, state_ok: false });
      save().click();
      await vi.advanceTimersByTimeAsync(20);
      expect(general().textContent).toContain("It is not known whether this was saved");
      held = answer(saved("o/r:Release"), { revision: 5 });
      await vi.advanceTimersByTimeAsync(CHECK_AFTER_MS[0]! + 20);
      expect([general().hidden, input("T_TEXT").value, count()]).toEqual([true, "", "1 change not saved yet"]);
    } finally {
      vi.useRealTimers();
    }
  });

  /** A panel whose one save waits for release(); reads answer *read*. */
  async function saving(read: () => unknown = () => ok(answer(FIELDS()))) {
    let release: (value: unknown) => void = () => {};
    const request = vi.fn(({ method }: { method: string }) => (method === "GET" ? Promise.resolve(read()) : new Promise((resolve) => { release = resolve; })));
    const panel = open(request as never);
    await flush();
    return { panel, request, release: (value: unknown) => release(value) };
  }
  const textField = (value: string, over: Partial<CardField> = {}) => field("T_TEXT", "text", { source: "saved", value, status: "set", saved_by: "a@example.com", ...over });
  const withText = (value: string, revision: number) => answer([textField(value), ...FIELDS().slice(1)], { revision });
  const saveNote = () => document.querySelector(".cs-save-note")!.textContent;
  const other = (env = "T_TEXT") => document.querySelector<HTMLElement>(`[data-field="${env}"] .cs-other`)!;

  it("keeps the old value typed again while the save of a new one runs, as a change not saved yet", async () => {
    setCards(withText("A", 4));
    const { release, request } = await saving(() => ok(withText("A", 4)));
    type("T_TEXT", "B");
    save().click();
    type("T_TEXT", "A");
    // A read that lands before the answer changes nothing about it.
    setCards(withText("B", 5));
    expect([input("T_TEXT").value, other().hidden]).toEqual(["A", true]);
    release(ok(withText("B", 5)));
    await flush();
    expect(input("T_TEXT").value).toBe("A");
    expect(saveNote()).toBe("Saved. 1 change not saved yet");
    expect(other().hidden).toBe(true);
    save().click();
    expect(request.mock.calls.at(-1)![0]).toMatchObject({ body: { values: { T_TEXT: "A" }, revision: 5 } });
  });

  it("keeps the old value typed again after a save without an answer, until a read says what is saved", async () => {
    setCards(withText("A", 4));
    let down = false;
    const { release, request } = await saving(() => {
      if (down) throw new Error("The connection dropped.");
      return ok(withText("A", 4));
    });
    const lose = async () => {
      down = true;
      type("T_TEXT", "B");
      save().click();
      type("T_TEXT", "A");
      release({ ok: false, status: 503, body: { error: { code: "x", message: "Restarting" } } });
      await flush();
    };
    await lose();
    expect(document.querySelector('.cs-here [data-error-for=""]')!.textContent).toContain("Your typing is kept.");
    expect([input("T_TEXT").value, saveNote(), save().disabled]).toEqual(["A", "1 change not saved yet", false]);
    // It did land: the typing stays, over what this page itself saved.
    setCards(withText("B", 5));
    expect([input("T_TEXT").value, saveNote(), other().hidden]).toEqual(["A", "1 change not saved yet", true]);
    save().click();
    expect(request.mock.calls.filter(([c]) => c.method === "POST").at(-1)![0]).toMatchObject({ body: { values: { T_TEXT: "A" }, revision: 5 } });
    release(ok(withText("A", 6)));
    await flush();
    // The next one did not land: the read shows the same value, so nothing is left to save.
    await lose();
    expect(saveNote()).toBe("1 change not saved yet");
    setCards(withText("A", 6));
    expect([input("T_TEXT").value, saveNote(), save().disabled]).toEqual(["A", "", true]);
  });

  it("holds no change when the old value was typed again and the save was refused", async () => {
    setCards(withText("A", 4));
    const { release } = await saving(() => ok(withText("A", 4)));
    type("T_TEXT", "B");
    save().click();
    type("T_TEXT", "A");
    release({ ok: false, status: 422, body: { error: { code: "x", message: "Refused." } } });
    await flush();
    expect([input("T_TEXT").value, saveNote(), save().disabled]).toEqual(["A", "", true]);
  });

  it("drops a draft, and says so, when the server takes its field, so Save never sends what nobody sees", async () => {
    setCards(answer(FIELDS()));
    const { request } = await saving();
    type("T_TEXT", "mine");
    type("T_LIST", "kept");
    setCards(answer([envField("T_TEXT"), ...FIELDS().slice(1)], { revision: 5 }));
    expect(document.querySelector(".cs-dropped")!.textContent).toBe("What you typed in Label of T_TEXT was dropped: it is set on the server now.");
    expect(saveNote()).toBe("1 change not saved yet");
    setCards(answer(FIELDS(), { revision: 6 }));
    expect([input("T_TEXT").value, input("T_LIST").value]).toEqual(["", "kept"]);
    save().click();
    expect(request.mock.calls.at(-1)![0]).toMatchObject({ body: { values: { T_LIST: "kept" } } });
  });

  it("takes the words about dropped typing away when the field can be typed again and at the next save", async () => {
    setCards(answer(FIELDS()));
    await saving();
    const said = () => document.querySelector(".cs-dropped")!.textContent;
    const taken = (revision: number) => setCards(answer([envField("T_TEXT"), ...FIELDS().slice(1)], { revision }));
    type("T_TEXT", "mine");
    taken(5);
    // A read that changes nothing leaves them.
    taken(6);
    expect(said()).toContain("was dropped");
    setCards(answer(FIELDS(), { revision: 7 }));
    expect(said()).toBe("");
    type("T_TEXT", "mine");
    type("T_LIST", "kept");
    taken(8);
    expect(said()).toContain("was dropped");
    save().click();
    expect(said()).toBe("");
  });

  it("names the field by its label where the server names the variable", async () => {
    setCards(answer(FIELDS()));
    const { release } = await saving();
    const errorFor = (env: string) => document.querySelector(`.cs-here [data-error-for="${env}"]`)!.textContent;
    const refuse = async (message: string) => {
      save().click();
      release({ ok: false, status: 422, body: { error: { code: "invalid_setting", message } } });
      await flush();
    };
    type("T_LIST", "x");
    await refuse("T_LIST must be a list of owner/repo names");
    expect(errorFor("T_LIST")).toBe("Label of T_LIST must be a list of owner/repo names");
    // About another field of the card: beside Save, by its label too.
    await refuse("T_DATE must be a date written YYYY-MM-DD");
    expect([errorFor("T_LIST"), errorFor("")]).toEqual(["", "Label of T_DATE must be a date written YYYY-MM-DD"]);
  });

  it("says beside the field that somebody else saved another value, before Save puts this one in its place", async () => {
    setCards(withText("old", 4));
    const { request } = await saving(() => ok(withText("old", 4)));
    type("T_TEXT", "mine");
    expect(other().hidden).toBe(true);
    setCards(withText("theirs", 5));
    expect(input("T_TEXT").value).toBe("mine");
    expect(other().textContent).toBe('Somebody saved "theirs" meanwhile. Saving puts yours in its place.');
    expect(input("T_TEXT").getAttribute("aria-describedby")!.split(" ")).toContain(other().id);
    type("T_TEXT", "mine too");
    expect(other().hidden).toBe(false);
    const long = "x".repeat(200);
    setCards(withText(long, 6));
    expect(other().textContent!.length).toBeLessThan(150);
    expect(other().title).toBe(long);
    setCards(answer(FIELDS(), { revision: 7 }));
    expect(other().textContent).toContain("Somebody cleared this value meanwhile.");
    // Defaults from an unreadable card file are not somebody's change.
    setCards(answer(FIELDS(), { revision: 0, state_ok: false }));
    expect(other().hidden).toBe(true);
    setCards(withText("theirs", 8));
    save().click();
    expect(request.mock.calls.at(-1)![0]).toMatchObject({ body: { values: { T_TEXT: "mine too" }, revision: 8 } });
    expect(other().hidden).toBe(false);
  });

  it("lets the words about a lost save go with the next answer, and a refusal when the tab is left", async () => {
    setCards(answer(FIELDS()));
    let down = false;
    const request = vi.fn(async ({ method }: { method: string }) => {
      if (method === "POST") down = true;
      if (down) throw new Error("The connection dropped.");
      return ok(answer(FIELDS()));
    });
    const panel = open(request as never);
    await flush();
    const general = () => document.querySelector<HTMLElement>('.cs-here [data-error-for=""]')!;
    type("T_TEXT", "abc");
    save().click();
    await flush();
    expect(general().textContent).toContain("It is not known whether this was saved");
    setCards(answer(FIELDS(), { revision: 5 }));
    expect(general().hidden).toBe(true);
    expect(input("T_TEXT").value).toBe("abc");
    request.mockResolvedValue({ ok: false, status: 403, body: { error: { code: "x", message: "Sign in again." } } } as never);
    save().click();
    await flush();
    expect(general().textContent).toBe("Sign in again.");
    setCards(answer(FIELDS(), { revision: 6 }));
    expect(general().hidden).toBe(false);
    panel.leave();
    expect(general().hidden).toBe(true);
    expect(input("T_TEXT").value).toBe("abc");
  });

  it("names a default once", () => {
    setCards(answer([field("A", "number", { source: "default", default: "6", hint: "Most clips. Default 6." }), field("B", "number", { source: "default", default: "7", hint: "Most clips." })]));
    open();
    const hintOf = (env: string) => document.querySelector(`[data-field="${env}"] .cs-hint`)!.textContent;
    expect(hintOf("A")).toBe("Most clips. Default 6. Type to change it.");
    expect(hintOf("B")).toBe("Most clips. Default 7. Type to change it.");
  });

  it("counts only the fields it lists: the Git card's accounts stand for the token field", () => {
    const git = { ...answer([envField("A"), field("B", "list"), field("AE_GIT_TOKEN_", "secret", { editable: false, unit: "account", count: 0 })]).cards[0]!, id: "git" };
    expect(setupWords(git, false)).toBe("1 of 2 is set on the server, 1 is empty.");
    expect(setupWords(git, true)).toContain("Not set up: Label of B is empty.");
    setCards({ revision: 4, state_ok: true, cards: [git] });
    opened.push(openCardsPanel(context(vi.fn()), { into: document.body, focus: "git" }));
    const shown = document.querySelectorAll(".cs-setup [data-field]").length;
    expect(document.querySelector(".cs-sum")!.textContent).toContain(`1 of ${shown} is set`);
  });

  it("never calls what the host reads empty", () => {
    const row = answer([field("A", "text", { host: true })]).cards[0]!;
    expect(setupWords(row, true)).toContain("Not set up: Label of A is read on the host.");
  });

  it("copies a variable name and says so beside the list", async () => {
    setCards(answer([envField("A_NAME")]));
    open();
    Object.defineProperty(document, "execCommand", { configurable: true, value: () => true });
    const copy = document.querySelector<HTMLButtonElement>('[aria-label="Copy the variable name A_NAME"]')!;
    copy.click();
    await flush();
    expect(document.querySelector(".cs-copied")!.textContent).toBe("Copied A_NAME");
    Reflect.deleteProperty(document, "execCommand");
  });

  it("shows a name that ends in an underscore as the start of one name each, and copies that start", async () => {
    setCards(answer([envField("A_URL_", { unit: "capacity", count: 1 }), envField("B_TOKEN_", { unit: "account" })]));
    open();
    const code = (env: string) => document.querySelector(`[data-field="${env}"] code`)!.textContent;
    expect([code("A_URL_"), code("B_TOKEN_")]).toEqual(["A_URL_<one for each capacity>", "B_TOKEN_<one for each account>"]);
    let copied = "";
    Object.defineProperty(document, "execCommand", { configurable: true, value: () => { copied = document.querySelector<HTMLTextAreaElement>("textarea.clip")!.value; return true; } });
    document.querySelector<HTMLButtonElement>('[aria-label="Copy the start of the variable name A_URL_"]')!.click();
    await flush();
    expect([copied, document.querySelector(".cs-copied")!.textContent]).toEqual(["A_URL_", "Copied A_URL_, the part before the capacity"]);
    Reflect.deleteProperty(document, "execCommand");
  });
});
