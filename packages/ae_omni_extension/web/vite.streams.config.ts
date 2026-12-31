// The streams site's page (2026-12-11, Social tab PR 5): a second IIFE build of the same sources, entry
// src/streamsSite.ts, written to ae_omni_extension/streams/ (streams.js, streams.css), which
// ae_omni_policies/streams_site.py serves under /ae-streams/static/. Kept apart from vite.config.ts so the
// extension's own build stays the one upstream's hello-page example uses; `just ext-build` diffs both
// folders.
import { resolve } from "node:path";

export default {
  build: {
    outDir: resolve(import.meta.dirname, "../src/ae_omni_extension/streams"),
    emptyOutDir: true,
    lib: {
      entry: resolve(import.meta.dirname, "src/streamsSite.ts"),
      name: "AnalyticEndeavorsStreams",
      formats: ["iife"],
      fileName: () => "streams.js",
    },
    rollupOptions: {
      output: {
        assetFileNames: (asset: { names: string[] }) =>
          asset.names.some((name) => name.endsWith(".css")) ? "streams.css" : "[name][extname]",
      },
    },
  },
};
