// @vitest-environment jsdom
// The shared bundle's entry registers no area: whatever builds from it alone has only the shared tabs.
import { describe, expect, it, vi } from "vitest";
import { registeredAreas } from "../src/areas";

vi.mock("@omnigent/extension-sdk", () => ({ defineExtension: vi.fn() }));
vi.mock("../src/start", () => ({ startApp: vi.fn() }));

describe("the shared entry", () => {
  it("starts the app with no area registered", async () => {
    await import("../src/main");
    const { startApp } = await import("../src/start");
    expect(startApp).toHaveBeenCalledOnce();
    expect(registeredAreas()).toEqual([]);
  });
});
