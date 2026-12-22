// Bundle one engine's packages into one plain script (an IIFE, no import, no fetch) with esbuild.
// usage: node bundle_engine.mjs --work <folder> --entry <entry.js> --out <engine.js>
import { createRequire } from "node:module";
import path from "node:path";

const args = Object.fromEntries(process.argv.slice(2).reduce((pairs, value, index, all) =>
  value.startsWith("--") ? [...pairs, [value.slice(2), all[index + 1]]] : pairs, []));
if (!args.work || !args.entry || !args.out) {
  console.error("usage: node bundle_engine.mjs --work <folder> --entry <entry.js> --out <engine.js>");
  process.exit(2);
}
const workRequire = createRequire(path.join(path.resolve(args.work), "package.json"));
const esbuild = workRequire("esbuild");
const result = esbuild.buildSync({
  entryPoints: [path.resolve(args.entry)],
  outfile: path.resolve(args.out),
  bundle: true,
  format: "iife",
  platform: "browser",
  minify: true,
  legalComments: "none",
  absWorkingDir: path.resolve(args.work),
  nodePaths: [path.join(path.resolve(args.work), "node_modules")],
  define: { "process.env.NODE_ENV": '"production"' },
  logLevel: "error",
});
console.log(JSON.stringify({ out: path.resolve(args.out), errors: result.errors.length, warnings: result.warnings.length }));
