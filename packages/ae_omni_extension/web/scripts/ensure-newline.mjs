// Vite writes the bundle without a trailing newline; the committed dist is
// diffed by `just ext-build`, and a file that ends without one trips
// end-of-file checks. Same script as upstream's hello-page example.
import { existsSync } from "node:fs";
import { readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

// The streams site's page (2026-12-11) is a second build into streams/.
// The complete build of packages/ae_private (2026-12-31) is there only when that folder is.
const built = ["dist/extension.js", "dist/extension.css", "streams/streams.js", "streams/streams.css"].map((name) =>
  resolve(import.meta.dirname, "../../src/ae_omni_extension", name),
);
for (const name of ["extension.js", "extension.css"]) built.push(resolve(import.meta.dirname, "../../../ae_private/dist", name));

for (const path of built.filter((file) => existsSync(file))) {
  const content = await readFile(path, "utf8");
  if (!content.endsWith("\n")) await writeFile(path, `${content}\n`);
}
