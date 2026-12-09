// Bundles src/plugin.js (+ @elgato/streamdeck) into one file the Stream Deck
// app runs with its own Node. koffi (native FFI) stays OUTSIDE the bundle:
// copy_native.mjs puts it into bin/node_modules/koffi, where Node finds it.
import commonjs from "@rollup/plugin-commonjs";
import nodeResolve from "@rollup/plugin-node-resolve";

export default {
	input: "src/plugin.js",
	external: ["koffi"],
	output: {
		file: "com.halvar.ircam.sdPlugin/bin/plugin.js",
		format: "es",
		sourcemap: false,
		inlineDynamicImports: true,
	},
	plugins: [
		nodeResolve({ preferBuiltins: true, exportConditions: ["node"] }),
		commonjs(),
		{
			name: "emit-module-package-file",
			generateBundle() {
				this.emitFile({ fileName: "package.json", source: '{ "type": "module" }\n', type: "asset" });
			},
		},
	],
};
