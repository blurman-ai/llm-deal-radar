// Managed by baseline: update through stalker/check.py --install.
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";

const [dist, expected] = process.argv.slice(2);
if (!dist || !["enabled", "disabled"].includes(expected)) {
  throw new Error("usage: node scripts/check-stalker-build.mjs <dist> enabled|disabled");
}
const source = readFileSync(new URL("../src/shared/stalker/install.ts", import.meta.url), "utf8");
const marker = source.match(/version: "([^"]+)"/)?.[1];
if (!marker) throw new Error("stalker version was not found in runtime");
const scripts = readdirSync(dist, { recursive: true }).filter((file) => file.endsWith(".js"));
if (!scripts.length) throw new Error("Build output was not found");
const present = scripts.some((file) => readFileSync(path.join(dist, file), "utf8").includes(marker));
if (present !== (expected === "enabled")) {
  throw new Error(`stalker: expected ${expected}, API ${present ? "present" : "absent"}`);
}
console.log(`stalker build: ${expected} — ok`);
