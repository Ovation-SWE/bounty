// Builds dist/bounty.global.js: the same SDK for pages that load scripts without modules.
// It defines window.BountySDK = { Bounty, Meter, Pairing, MemoryStorage, BountyError, NotPaired }.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = readFileSync(join(root, "src/bounty.js"), "utf8");
const names = [...src.matchAll(/^export class (\w+)/gm)].map((m) => m[1]);
const body = src.replace(/^export class /gm, "class ");
const out = `// Generated from src/bounty.js by scripts/build-global.js. Do not edit.
(function (global) {
"use strict";
${body}
global.BountySDK = { ${names.join(", ")} };
})(typeof window !== "undefined" ? window : globalThis);
`;
mkdirSync(join(root, "dist"), { recursive: true });
writeFileSync(join(root, "dist/bounty.global.js"), out);
console.log(`dist/bounty.global.js: ${names.join(", ")}`);
