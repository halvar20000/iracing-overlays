// Copies koffi's JS entry + ONLY its Windows binaries into the plugin
// (bin/node_modules/koffi). The whole npm package is ~80 MB (every OS).
import { cpSync, mkdirSync, rmSync } from "node:fs";

const src = "node_modules/koffi";
const dst = "com.halvar.ircam.sdPlugin/bin/node_modules/koffi";
rmSync(dst, { recursive: true, force: true });
mkdirSync(dst, { recursive: true });
for (const f of ["index.js", "indirect.js", "package.json", "LICENSE.txt"]) cpSync(`${src}/${f}`, `${dst}/${f}`);
for (const t of ["win32_x64", "win32_arm64"]) {
	cpSync(`${src}/build/koffi/${t}/koffi.node`, `${dst}/build/koffi/${t}/koffi.node`, { recursive: true });
}
console.log(`koffi (Windows) -> ${dst}`);
