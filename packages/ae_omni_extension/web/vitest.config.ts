// The page's unit tests (2026-09-24): the lot's Resume flow and the card
// toggle against a stub ExtensionContext, in jsdom. Kept apart from
// vite.config.ts so the library build config stays the one upstream's
// hello-page example uses.
import { resolve } from "node:path";

// The tests run in the box's zone wherever they run (2026-12-04). Some expect a
// browser in America/Los_Angeles (the Social composer's datetime-local values),
// and CI's hosted runners, used for Dependabot branches, are on UTC. Set here,
// before vitest starts its workers, so they inherit it.
process.env.TZ = "America/Los_Angeles";

export default {
  resolve: {
    alias: {
      // serverBridge.test.ts imports upstream's real request parser, which imports this module.
      "@/lib/identity": resolve(import.meta.dirname, "test/stubs/identity.ts"),
      "@omnigent/extension-sdk": resolve(
        import.meta.dirname,
        "../../../upstream/sdks/web-extension/src/index.ts",
      ),
    },
  },
  // streamDetails.test.ts reads the built streams page, which is outside this folder. Without this it loads only when
  // another test file came first (2026-12-31).
  server: { fs: { allow: [resolve(import.meta.dirname, "../../..")] } },
  test: {
    environment: "jsdom",
    include: ["test/**/*.test.ts"],
    // Vitest blanks CSS by default; layout.test.ts reads the stylesheet's
    // rules as text (2026-09-25).
    css: { include: [/\.css/] },
    // A busy CI runner took 5.3 s against the 5 s default (2026-12-16).
    testTimeout: 15000,
  },
};
