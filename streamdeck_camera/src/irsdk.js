// iRacing SDK memory layout — pure functions over a Buffer (no Windows calls,
// so everything here runs in the tests on any OS).
//
// The sim publishes a memory-mapped file "Local\IRSDKMemMapFileName":
//   irsdk_header (112 bytes, all int32 little-endian)
//     0 ver  4 status  8 tickRate  12 sessionInfoUpdate  16 sessionInfoLen
//     20 sessionInfoOffset  24 numVars  28 varHeaderOffset  32 numBuf
//     36 bufLen  40 pad[2]  48 varBuf[4] = {tickCount, bufOffset, pad[2]} x 16 bytes
//   irsdk_varHeader (144 bytes): 0 type  4 offset  8 count  12 countAsTime(+3 pad)
//     16 name[32]  48 desc[64]  112 unit[32]
//   session info = YAML text (cp1252) at sessionInfoOffset.
// Camera switching is a window broadcast ("IRSDK_BROADCASTMSG"):
//   wParam = MAKELONG(msg, var1), lParam = MAKELONG(var2, var3)
//   CamSwitchPos = 0 (position, group, camera), CamSwitchNum = 1 (car number,
//   group, camera), CamSetState = 2 (state).

export const HEADER_LEN = 112;
export const VAR_HEADER_LEN = 144;
export const ST_CONNECTED = 1;

export const MSG = { CamSwitchPos: 0, CamSwitchNum: 1, CamSetState: 2 };

// irsdk_CameraState bits (pyirsdk CameraState). Only the changeable ones may
// be written; the cam TOOL bit must never be set (it brings up iRacing's HUD).
export const CAM = { TOOL: 0x0004, UI_HIDDEN: 0x0008, AUTO_SHOT: 0x0010, CHANGEABLE: 0x01fc };

const TYPE_SIZE = { 0: 1, 1: 1, 2: 4, 3: 4, 4: 4, 5: 8 };

export function readHeader(buf) {
	const i = (o) => buf.readInt32LE(o);
	const h = {
		ver: i(0), status: i(4), tickRate: i(8), sessionInfoUpdate: i(12),
		sessionInfoLen: i(16), sessionInfoOffset: i(20), numVars: i(24),
		varHeaderOffset: i(28), numBuf: i(32), bufLen: i(36), varBuf: [],
	};
	for (let k = 0; k < 4; k++) h.varBuf.push({ tickCount: i(48 + k * 16), bufOffset: i(52 + k * 16) });
	return h;
}

/** Bytes needed to read everything the header points at. */
export function extent(h) {
	let end = HEADER_LEN;
	end = Math.max(end, h.varHeaderOffset + h.numVars * VAR_HEADER_LEN);
	end = Math.max(end, h.sessionInfoOffset + h.sessionInfoLen);
	for (const b of h.varBuf.slice(0, Math.max(0, Math.min(4, h.numBuf)))) end = Math.max(end, b.bufOffset + h.bufLen);
	return end;
}

function cstr(buf, off, len) {
	const raw = buf.subarray(off, off + len);
	const z = raw.indexOf(0);
	return raw.subarray(0, z < 0 ? raw.length : z).toString("latin1");
}

export function readVarHeaders(buf, h) {
	const out = new Map();
	for (let k = 0; k < h.numVars; k++) {
		const o = h.varHeaderOffset + k * VAR_HEADER_LEN;
		const name = cstr(buf, o + 16, 32);
		out.set(name, { type: buf.readInt32LE(o), offset: buf.readInt32LE(o + 4), count: buf.readInt32LE(o + 8) });
	}
	return out;
}

/** Offset of the newest telemetry buffer (highest tickCount). */
export function latestBufOffset(h) {
	let best = null;
	for (const b of h.varBuf.slice(0, Math.max(1, Math.min(4, h.numBuf)))) {
		if (!best || b.tickCount > best.tickCount) best = b;
	}
	return best ? best.bufOffset : 0;
}

export function readVar(buf, h, vars, name, index = 0) {
	const v = vars.get(name);
	if (!v || index >= v.count) return null;
	const o = latestBufOffset(h) + v.offset + index * (TYPE_SIZE[v.type] || 4);
	switch (v.type) {
		case 0: return buf.readUInt8(o);
		case 1: return buf.readUInt8(o) !== 0;
		case 2: case 3: return buf.readInt32LE(o);
		case 4: return buf.readFloatLE(o);
		case 5: return buf.readDoubleLE(o);
		default: return null;
	}
}

export function readSessionInfo(buf, h) {
	if (h.sessionInfoLen <= 0) return "";
	return cstr(buf, h.sessionInfoOffset, h.sessionInfoLen);
}

// --- session YAML (only the bits we need, no YAML library) -----------------

/** The lines of a top-level YAML section ("CameraInfo:", "DriverInfo:"). */
function section(yaml, key) {
	const lines = yaml.split(/\r?\n/);
	const start = lines.findIndex((l) => l === `${key}:` || l.startsWith(`${key}:`));
	if (start < 0) return [];
	const out = [];
	for (let k = start + 1; k < lines.length; k++) {
		const l = lines[k];
		if (l && !/^\s/.test(l) && !l.startsWith("-")) break;   // next top-level key
		out.push(l);
	}
	return out;
}

function val(s) {
	let v = s.trim();
	if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) v = v.slice(1, -1);
	return v;
}

/** CameraInfo.Groups -> [{num, name}] in the sim's order. */
export function parseCameraGroups(yaml) {
	const groups = [];
	let cur = null;
	for (const l of section(yaml, "CameraInfo")) {
		let m = /^\s*-\s*GroupNum:\s*(-?\d+)/.exec(l);
		if (m) { cur = { num: +m[1], name: "" }; groups.push(cur); continue; }
		m = /^\s*GroupName:\s*(.*)$/.exec(l);
		if (m && cur && !cur.name) cur.name = val(m[1]);
	}
	return groups.filter((g) => g.name);
}

/** WeekendInfo -> "Monza Combined" (display name + layout), else TrackName. */
export function parseTrackName(yaml) {
	const get = (key) => {
		for (const l of section(yaml, "WeekendInfo")) {
			const m = new RegExp(`^\\s*${key}:\\s*(.*)$`).exec(l);
			if (m) return val(m[1]);
		}
		return "";
	};
	const disp = get("TrackDisplayName"), cfg = get("TrackConfigName");
	if (disp) return cfg && !disp.toLowerCase().includes(cfg.toLowerCase()) ? `${disp} ${cfg}` : disp;
	return get("TrackName");
}

/** DriverInfo.Drivers -> Map(carIdx -> car number string as iRacing shows it). */
export function parseCarNumbers(yaml) {
	const out = new Map();
	let idx = null;
	for (const l of section(yaml, "DriverInfo")) {
		let m = /^\s*-\s*CarIdx:\s*(\d+)/.exec(l);
		if (m) { idx = +m[1]; continue; }
		m = /^\s*CarNumber:\s*(.*)$/.exec(l);
		if (m && idx !== null && !out.has(idx)) out.set(idx, val(m[1]));
	}
	return out;
}

// --- helpers -----------------------------------------------------------------

const squash = (s) => String(s || "").toLowerCase().replace(/[\s_\-]+/g, "");

/** Camera group by NAME: exact (any case) -> ignoring blanks ("TV 1" = "TV1")
 *  -> contained in a group name (shortest wins). Numbers change between tracks
 *  and sim updates, names do not. */
export function resolveGroup(name, groups) {
	const want = String(name || "").trim().toLowerCase();
	if (!want) return null;
	let g = groups.find((x) => x.name.toLowerCase() === want);
	if (g) return g;
	const sq = squash(want);
	g = groups.find((x) => squash(x.name) === sq);
	if (g) return g;
	const hits = groups.filter((x) => containsWhole(squash(x.name), sq)).sort((a, b) => a.name.length - b.name.length);
	return hits[0] || null;
}

/** `part` inside `text`, but never cutting through a number:
 *  "turn1" is in "turn1exit", NOT in "turn10" / "turn21" (FCP: Turn 1 .. Turn 14). */
export function containsWhole(text, part) {
	const digit = (c) => c >= "0" && c <= "9";
	for (let i = text.indexOf(part); i >= 0; i = text.indexOf(part, i + 1)) {
		const before = text[i - 1], after = text[i + part.length];
		if (digit(part[0]) && before && digit(before)) continue;
		if (digit(part[part.length - 1]) && after && digit(after)) continue;
		return true;
	}
	return false;
}

/** iRacing's padded car number ("007" != "7"), same as pyirsdk _pad_car_num. */
export function padCarNum(num) {
	const s = String(num ?? "").trim();
	if (!/^\d+$/.test(s)) return null;
	const len = s.length;
	let zero = len - s.replace(/^0+/, "").length;
	if (zero > 0 && len === zero) zero -= 1;
	const n = parseInt(s, 10);
	if (zero) {
		const place = n > 99 ? 3 : n > 9 ? 2 : 1;
		return n + 1000 * (place + zero);
	}
	return n;
}

const word = (x) => x & 0xffff;
/** [wParam, lParam] of a broadcast message. */
export function broadcastParams(msg, var1 = 0, var2 = 0, var3 = 0) {
	return [((word(var1) << 16) | word(msg)) >>> 0, ((word(var3) << 16) | word(var2)) >>> 0];
}
