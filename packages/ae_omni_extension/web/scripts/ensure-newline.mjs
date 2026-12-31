// Vite writes the bundle without a trailing newline; the committed dist is
// diffed by `just ext-build`, and a file that ends without one trips
// end-of-file checks. Same script as upstream's hello-page example.
import { readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

// The streams site's page (2026-12-11) is a second build into streams/.
for (const name of ["dist/extension.js", "dist/extension.css", "streams/streams.js", "streams/streams.css"]) {
  const path = resolve(import.meta.dirname, "../../src/ae_omni_extension", name);
  const content = await readFile(path, "utf8");
  if (!content.endsWith("\n")) await writeFile(path, `${content}\n`);
}
