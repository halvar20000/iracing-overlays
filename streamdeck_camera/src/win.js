// Windows side: iRacing's memory-mapped file and the window broadcast, via
// koffi (FFI). koffi is NOT bundled — it ships in bin/node_modules/koffi
// (only its Windows binaries, see copy_native.mjs) and is loaded on first use.
import { createRequire } from "node:module";

const MEM_NAME = "Local\\IRSDKMemMapFileName";
const FILE_MAP_READ = 0x0004;
const HWND_BROADCAST = 0xffff;

let api = null;

function load() {
	if (api) return api;
	const koffi = createRequire(import.meta.url)("koffi");
	const k32 = koffi.load("kernel32.dll");
	const u32 = koffi.load("user32.dll");
	api = {
		koffi,
		OpenFileMappingW: k32.func("void* __stdcall OpenFileMappingW(uint32_t access, int inherit, const char16_t *name)"),
		MapViewOfFile: k32.func("void* __stdcall MapViewOfFile(void *h, uint32_t access, uint32_t hi, uint32_t lo, uintptr_t bytes)"),
		UnmapViewOfFile: k32.func("int __stdcall UnmapViewOfFile(void *p)"),
		CloseHandle: k32.func("int __stdcall CloseHandle(void *h)"),
		VirtualQuery: k32.func("uintptr_t __stdcall VirtualQuery(void *p, void *info, uintptr_t len)"),
		RegisterWindowMessageW: u32.func("uint32_t __stdcall RegisterWindowMessageW(const char16_t *name)"),
		SendNotifyMessageW: u32.func("int __stdcall SendNotifyMessageW(uintptr_t hwnd, uint32_t msg, uintptr_t w, intptr_t l)"),
	};
	return api;
}

/** Size of the mapped region (MEMORY_BASIC_INFORMATION.RegionSize). */
function regionSize(a, ptr) {
	const info = Buffer.alloc(48);
	if (!a.VirtualQuery(ptr, info, info.length)) return 0;
	return Number(info.readBigUInt64LE(24));       // x64 layout: RegionSize at 24
}

export function createWindowsMemory() {
	let handle = null, ptr = null, size = 0;
	return {
		open() {
			const a = load();
			handle = a.OpenFileMappingW(FILE_MAP_READ, 0, MEM_NAME);
			if (!handle) return false;
			ptr = a.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 0);
			if (!ptr) { a.CloseHandle(handle); handle = null; return false; }
			size = regionSize(a, ptr);
			return true;
		},
		view(len) {
			if (!ptr || (size && len > size)) return null;
			return Buffer.from(load().koffi.view(ptr, len));   // no copy: live memory
		},
		close() {
			const a = load();
			if (ptr) a.UnmapViewOfFile(ptr);
			if (handle) a.CloseHandle(handle);
			ptr = handle = null;
			size = 0;
		},
	};
}

export function createWindowsBroadcast() {
	let msgId = 0;
	return (wParam, lParam) => {
		const a = load();
		if (!msgId) msgId = a.RegisterWindowMessageW("IRSDK_BROADCASTMSG");
		if (!msgId) return false;
		return a.SendNotifyMessageW(HWND_BROADCAST, msgId, wParam, lParam | 0) !== 0;
	};
}
