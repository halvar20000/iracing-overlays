// Tests for the iRacing Kamera plugin: memory parsing, name -> group, the
// broadcast message, and end-to-end the BUILT plugin (bin/plugin.js) against
// a fake Stream Deck app + a fake iRacing memory file.  Run: npm test
// (after npm run build for the end-to-end part).
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { WebSocketServer } from "ws";
import {
	HEADER_LEN, MSG, VAR_HEADER_LEN, broadcastParams, padCarNum, parseCameraGroups,
	parseCarNumbers, resolveGroup,
} from "./src/irsdk.js";
import { CameraControl } from "./src/camera.js";
import { ICONS, autoIcon, keyStyle, renderKey, splitLabel } from "./src/keyimage.js";
import { buildProfile, buildSlotProfile, crc32, layoutPages, modelFor, safeName, zip } from "./src/profile.js";
import { moreLines, nextOffset, placeOf, slotGroup } from "./src/slots.js";
import { parseTrackName } from "./src/irsdk.js";
import { execFileSync } from "node:child_process";

let ok = 0, fail = 0;
function check(name, cond, info = "") {
	if (cond) ok++; else fail++;
	console.log(cond ? "[PASS]" : "[FAIL]", name, cond ? "" : info);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, ms = 4000) {
	const end = Date.now() + ms;
	while (Date.now() < end) { if (fn()) return true; await sleep(40); }
	return !!fn();
}

// --- a fake iRacing memory file, laid out like irsdk_header -------------------
function yamlFor(groups, drivers) {
	return [
		"---",
		"WeekendInfo:",
		" TrackName: snetterton 200",
		"CameraInfo:",
		" Groups:",
		...groups.flatMap(([num, name]) => [
			` - GroupNum: ${num}`,
			`   GroupName: ${name}`,
			"   Cameras:",
			"   - CameraNum: 1",
			`     CameraName: CamA`,
		]),
		"DriverInfo:",
		" DriverCarIdx: 0",
		" Drivers:",
		...drivers.flatMap(([idx, number, name]) => [` - CarIdx: ${idx}`, `   UserName: ${name}`, `   CarNumber: "${number}"`, `   CarNumberRaw: ${parseInt(number, 10)}`]),
		"",
		"...",
	].join("\n");
}

function buildMem({ groups, drivers, camGroup = 1, camCar = 0, camState = 0x0008, status = 1, sessionUpdate = 1 }) {
	const vars = [["CamCarIdx", 2], ["CamGroupNumber", 2], ["CamCameraState", 3], ["SessionTime", 5]];
	const yaml = Buffer.from(yamlFor(groups, drivers), "latin1");
	const varHeaderOffset = HEADER_LEN;
	const sessionInfoOffset = varHeaderOffset + vars.length * VAR_HEADER_LEN;
	const bufLen = 64;
	const buf0 = sessionInfoOffset + yaml.length + 16;
	const total = buf0 + 3 * bufLen;
	const b = Buffer.alloc(total);
	const hdr = [2, status, 60, sessionUpdate, yaml.length, sessionInfoOffset, vars.length, varHeaderOffset, 3, bufLen];
	hdr.forEach((v, k) => b.writeInt32LE(v, k * 4));
	// three buffers; the NEWEST (tickCount 30) is the middle one
	[[10, 0], [30, 1], [20, 2]].forEach(([tick, slot], k) => {
		b.writeInt32LE(tick, 48 + k * 16);
		b.writeInt32LE(buf0 + slot * bufLen, 52 + k * 16);
	});
	vars.forEach(([name, type], k) => {
		const o = varHeaderOffset + k * VAR_HEADER_LEN;
		b.writeInt32LE(type, o); b.writeInt32LE(k * 8, o + 4); b.writeInt32LE(1, o + 8);
		b.write(name, o + 16, "latin1");
	});
	yaml.copy(b, sessionInfoOffset);
	for (let slot = 0; slot < 3; slot++) {
		const base = buf0 + slot * bufLen;
		const stale = slot !== 1;               // old buffers carry other values
		b.writeInt32LE(stale ? 99 : camCar, base + 0);
		b.writeInt32LE(stale ? 99 : camGroup, base + 8);
		b.writeInt32LE(stale ? 0 : camState, base + 16);
	}
	return b;
}

const fakeMemory = (getBuf) => {
	const m = { opens: 0, closes: 0 };
	m.open = () => { m.opens++; return !!getBuf(); };
	m.view = (len) => { const b = getBuf(); return b && b.length >= len ? b.subarray(0, len) : null; };
	m.close = () => { m.closes++; };
	return m;
};

const SNET = [[1, "Nose"], [2, "Gearbox"], [3, "Roll Bar"], [9, "TV1"], [10, "TV2"], [11, "TV3"], [12, "Blimp"], [13, "Chase"], [14, "Pit Lane"], [15, "Gyro"], [16, "Scenic"]];
const DRIVERS = [[0, "0", "Pace Car"], [3, "007", "Bond J"], [5, "12", "Kuebler B"]];

// --- 1. parsing ---------------------------------------------------------------
{
	const y = yamlFor(SNET, DRIVERS);
	const g = parseCameraGroups(y);
	check("camera groups parsed in order", g.length === SNET.length && g[3].name === "TV1" && g[3].num === 9 && g[8].name === "Pit Lane");
	check("camera names do not pick up CameraName lines", !g.some((x) => x.name === "CamA"));
	const cars = parseCarNumbers(y);
	check("car numbers keep leading zeros", cars.get(3) === "007" && cars.get(5) === "12");
	check("no CameraInfo -> no groups", parseCameraGroups("---\nWeekendInfo:\n x: 1\n") .length === 0);
	const q = parseCameraGroups("CameraInfo:\n Groups:\n - GroupNum: 4\n   GroupName: 'TV 1'\n   IsScenic: false\nDriverInfo:\n");
	check("quoted group name", q.length === 1 && q[0].name === "TV 1");
}

// --- 2. name -> group -----------------------------------------------------------
{
	const g = parseCameraGroups(yamlFor(SNET, DRIVERS));
	check("exact name, any case", resolveGroup("tv1", g)?.num === 9 && resolveGroup("BLIMP", g)?.num === 12);
	check("blanks ignored: 'TV 1' finds TV1", resolveGroup("TV 1", g)?.num === 9);
	check("'Pit' finds Pit Lane", resolveGroup("pit", g)?.name === "Pit Lane");
	check("unknown name -> null", resolveGroup("Drone T1", g) === null && resolveGroup("", g) === null);
	const fcp = parseCameraGroups(yamlFor([[1, "Nose"], [7, "TV 1"], [8, "Far Chase"], [9, "Chase"]], DRIVERS));
	check("custom camera file: 'TV1' finds 'TV 1', 'Chase' prefers Chase over Far Chase",
		resolveGroup("TV1", fcp)?.num === 7 && resolveGroup("Chase", fcp)?.num === 9);
	// FCP camera files: Turn 1 .. Turn 14, Drone T1 .. — a missing number must not hit a longer one
	const fcpTurns = parseCameraGroups(yamlFor([[1, "TV1"], [20, "Turn 2"], [28, "Turn 10"], [29, "Turn 11"], [30, "Turn 12"], [40, "Drone T1"], [41, "Drone T10"], [50, "Chase"]], DRIVERS));
	check("FCP: 'Turn 1' missing -> NOT Turn 10 / 11 / 12", resolveGroup("Turn 1", fcpTurns) === null);
	check("FCP: 'Turn 2' exact, 'turn10' finds Turn 10", resolveGroup("Turn 2", fcpTurns)?.num === 20 && resolveGroup("turn10", fcpTurns)?.num === 28);
	check("FCP: 'Drone T1' exact, not Drone T10", resolveGroup("drone t1", fcpTurns)?.num === 40);
	check("FCP: 'T10' finds Drone T10, 'Drone' finds Drone T1 (shortest)", resolveGroup("T10", fcpTurns)?.num === 41 && resolveGroup("Drone", fcpTurns)?.num === 40);
	check("'V1' still finds TV1 (part of a name)", resolveGroup("V1", fcpTurns)?.num === 1);
}

// --- 3. car number padding + message packing ----------------------------------
{
	check("padCarNum like pyirsdk", padCarNum("7") === 7 && padCarNum("10") === 10 && padCarNum("007") === 3007
		&& padCarNum("012") === 3012 && padCarNum("0") === 0 && padCarNum("07") === 2007 && padCarNum("x") === null);
	const [w, l] = broadcastParams(MSG.CamSwitchNum, 3007, 9, 0);
	check("broadcast params = MAKELONG(msg, car), MAKELONG(group, camera)", w === ((3007 << 16) | 1) >>> 0 && l === 9);
}

// --- 4. CameraControl against fake memory ----------------------------------------
{
	let mem = buildMem({ groups: SNET, drivers: DRIVERS, camGroup: 12, camCar: 3, camState: 0x0008 });
	const sent = [];
	let t = 0;
	const fm = fakeMemory(() => mem);
	const c = new CameraControl(fm, (w, l) => { sent.push([w, l]); return true; }, () => t);
	let s = c.poll();
	check("connected, groups read", s.connected && s.groups.length === SNET.length);
	check("current group read from the NEWEST telemetry buffer", s.current?.name === "Blimp", JSON.stringify(s.current));
	check("isActive by name", c.isActive("blimp") && !c.isActive("TV1"));

	let r = c.switchTo("TV1");
	check("switch: CamSwitchNum with the camera car's padded number (#007) and group 9",
		r.ok && sent.length === 1 && sent[0][0] === (((3007 << 16) | MSG.CamSwitchNum) >>> 0) && sent[0][1] === 9, JSON.stringify(sent));
	check("auto shot off -> no CamSetState sent", sent.length === 1);
	check("lit at once after the press", c.isActive("TV1"));

	sent.length = 0;
	mem = buildMem({ groups: SNET, drivers: DRIVERS, camGroup: 9, camCar: 5, camState: 0x0018 | 0x0004 });
	c.poll();
	r = c.switchTo("gyro");
	check("most exciting on: CamSetState first, auto shot + cam tool cleared, UI hidden kept",
		sent.length === 2 && sent[0][0] === (((0x0008 << 16) | MSG.CamSetState) >>> 0), JSON.stringify(sent));
	check("then the switch (car #12, group Gyro 15)", sent[1][0] === (((12 << 16) | 1) >>> 0) && sent[1][1] === 15);

	sent.length = 0;
	r = c.switchTo("Drone T1");
	check("group not on this track: refused, nothing sent", !r.ok && sent.length === 0 && /Strecke/.test(r.reason));

	sent.length = 0;
	mem = buildMem({ groups: SNET, drivers: DRIVERS, camGroup: 9, camCar: -1 });
	c.poll();
	c.switchTo("TV2");
	check("no car on camera: CamSwitchPos(1 = leader, group)", sent.length === 1 && sent[0][0] === (((1 << 16) | MSG.CamSwitchPos) >>> 0) && sent[0][1] === 10);

	// a sim update / other camera file renumbers the groups: same key, new number
	sent.length = 0;
	mem = buildMem({ groups: [[1, "Nose"], [4, "TV1"], [5, "TV2"], [20, "Blimp"]], drivers: DRIVERS, camGroup: 1, camCar: 3, sessionUpdate: 2 });
	c.poll();
	c.switchTo("Blimp");
	check("groups renumbered: the key still finds Blimp by name (now 20)", sent[0]?.[1] === 20, JSON.stringify(sent));

	// half-written session string (no CameraInfo yet) keeps the old list
	mem = buildMem({ groups: [], drivers: DRIVERS, camGroup: 4, sessionUpdate: 3 });
	s = c.poll();
	check("session info without camera groups: last list kept", s.groups.length === 4 && s.current?.name === "TV1");

	// iRacing quits: status 0 -> disconnected, file closed, reopened after 2 s only
	mem = buildMem({ groups: SNET, drivers: DRIVERS, status: 0 });
	s = c.poll();
	check("status not connected -> disconnected + closed", !s.connected && fm.closes >= 1);
	r = c.switchTo("TV1");
	check("press while disconnected: refused", !r.ok && /nicht verbunden/.test(r.reason));
	const opens = fm.opens;
	t += 500; c.poll();
	check("no reopen within 2 s", fm.opens === opens);
	mem = buildMem({ groups: SNET, drivers: DRIVERS, camGroup: 10 });
	t += 2000; s = c.poll();
	check("reopened after 2 s, connected again", s.connected && s.current?.name === "TV2");

	// no iRacing at all
	const none = new CameraControl(fakeMemory(() => null), () => true, () => 0);
	check("no memory file: not connected, never throws", none.poll().connected === false);
	const broken = new CameraControl({ open: () => true, view: () => { throw new Error("boom"); }, close() {} }, () => true, () => 0);
	check("read error: caught, reported, not connected", broken.poll().connected === false && broken.lastError === "boom");
}

// --- 4b. key pictures ----------------------------------------------------------------
{
	check("label: short name one line", JSON.stringify(splitLabel("TV1")) === '["TV1"]');
	check("label: long name split at the middle space", JSON.stringify(splitLabel("Curva del Serraglio")) === '["Curva del","Serraglio"]', JSON.stringify(splitLabel("Curva del Serraglio")));
	check("label: | and line break split by hand", JSON.stringify(splitLabel("Drone | Parab.")) === '["Drone","Parab."]' && JSON.stringify(splitLabel("A\nB C")) === '["A","B C"]');
	check("auto symbol from the name", autoIcon("Drone Parab.") === "drone" && autoIcon("Chopper") === "heli" && autoIcon("TV2") === "tv"
		&& autoIcon("Curva Biassono") === "curve" && autoIcon("Prima Variante") === "chicane" && autoIcon("Pit Lane") === "pit" && autoIcon("Foo") === "camera");
	// FCP names (Andreas, 10.12.): FCP spells "Variente"; start camera = finish flag
	check("auto symbol for FCP names", autoIcon("Prima Variente") === "chicane" && autoIcon("Starter Cam") === "flag"
		&& autoIcon("S/F Line") === "flag" && autoIcon("Grid Cam") === "flag" && autoIcon("Senna S") === "chicane"
		&& autoIcon("Dunlop Curve") === "curve" && autoIcon("StaticTV_03") === "tv" && autoIcon("Backstretch") === "straight");
	const st = keyStyle({ icon: "star", color: "#ff0000", label: "Mein|Text" }, "TV1");
	check("settings win over auto", st.icon === "star" && st.color === "#ff0000" && st.lines.join("/") === "Mein/Text");
	const bad = keyStyle({ icon: "nope", color: "red" }, "Blimp");
	check("unknown symbol / colour -> auto", bad.icon === "blimp" && /^#[0-9a-f]{6}$/.test(bad.color));
	const off = renderKey({ icon: "curve", color: "#b57cff", lines: ["Curva del", "Serraglio"] });
	const on = renderKey({ icon: "curve", color: "#b57cff", lines: ["Curva del", "Serraglio"], active: true });
	check("key svg: both lines, colour, valid root", off.startsWith("<svg") && off.includes(">Curva del<") && off.includes(">Serraglio<") && off.includes("#b57cff"));
	check("key svg: on air = green frame", on.includes("#3ddc6a") && !off.includes("#3ddc6a"));
	check("key svg: text only has no symbol, big font", !renderKey({ icon: "text", color: "#fff", lines: ["PitLane"] }).includes("translate("));
	check("key svg: text escaped", renderKey({ icon: "camera", color: "#fff", lines: ["A<B&C"] }).includes("A&lt;B&amp;C"));
	check("every symbol renders", Object.keys(ICONS).every((id) => renderKey({ icon: id, color: "#fff", lines: ["x"] }).endsWith("</svg>")));
}

// --- 4c. key stays lit while iRacing catches up -------------------------------------
{
	let t = 0, mem = buildMem({ groups: SNET, drivers: DRIVERS, camGroup: 12, camCar: 5 });
	const c = new CameraControl({ open: () => true, view: (n) => mem.subarray(0, n), close() {} }, () => true, () => t);
	c.poll();
	c.switchTo("TV1");
	t += 250; c.poll();                                   // sim still reports Blimp (12)
	check("switch: next poll still shows TV1 while iRacing catches up", c.isActive("TV1"));
	t += 2000; c.poll();                                  // never arrived: the truth wins
	check("switch: never confirmed -> real group after 1.5 s", c.isActive("Blimp"));
	c.switchTo("TV1"); t += 100;
	mem = buildMem({ groups: SNET, drivers: DRIVERS, camGroup: 3, camCar: 5 });   // someone picked another group
	c.poll();
	check("switch: another group reported -> follows it at once", !c.isActive("TV1"));
}

// --- 4d. page with all cameras (.streamDeckProfile) --------------------------------
/** stored zip -> Map(path -> string), checking each CRC */
function unzipStored(buf) {
	const out = new Map();
	let o = 0;
	while (buf.readUInt32LE(o) === 0x04034b50) {
		const crc = buf.readUInt32LE(o + 14), size = buf.readUInt32LE(o + 18);
		const nlen = buf.readUInt16LE(o + 26), xlen = buf.readUInt16LE(o + 28);
		const name = buf.subarray(o + 30, o + 30 + nlen).toString("utf8");
		const body = buf.subarray(o + 30 + nlen + xlen, o + 30 + nlen + xlen + size);
		if (crc32(body) !== crc) throw new Error("crc " + name);
		out.set(name, body.toString("utf8"));
		o += 30 + nlen + xlen + size;
	}
	return out;
}
function profileParts(files) {
	const m = files instanceof Map ? files : new Map(files);
	const root = [...m.keys()].find((k) => /^Profiles\/[^/]+\.sdProfile\/manifest\.json$/.test(k));
	const main = JSON.parse(m.get(root));
	const base = root.replace(/manifest\.json$/, "");
	const pages = main.Pages.Pages.map((id) => JSON.parse(m.get(`${base}Profiles/${id.toUpperCase()}/manifest.json`)));
	const def = m.get(`${base}Profiles/${main.Pages.Default.toUpperCase()}/manifest.json`);
	return { pkg: JSON.parse(m.get("package.json")), main, pages, def };
}
{
	check("track name: display name + layout", parseTrackName("WeekendInfo:\n TrackName: monza full\n TrackDisplayName: Autodromo Nazionale Monza\n TrackConfigName: Grand Prix\n") === "Autodromo Nazionale Monza Grand Prix");
	check("track name: only TrackName", parseTrackName("WeekendInfo:\n TrackName: snetterton 200\n") === "snetterton 200");
	check("models: XL + MK.2 known, Mini not", modelFor(2, 8, 4)?.model === "20GAT9902" && modelFor(0, 5, 3)?.model === "20GBA9901" && modelFor(1, 3, 2) === null);
	check("safe file name", safeName('Spa: "GP" / 2024?') === "Spa GP 2024");

	const names = (n) => Array.from({ length: n }, (_, k) => `Cam ${k + 1}`);
	const one = layoutPages(names(11), 5, 3);
	check("layout: 11 cams on 15 keys = one page, no page keys", one.length === 1 && one[0].length === 11 && one[0].every((x) => x.kind === "cam"));
	const exact = layoutPages(names(15), 5, 3);
	check("layout: 15 cams on 15 keys = one full page", exact.length === 1 && exact[0].length === 15);
	const many = layoutPages(names(35), 8, 4);        // The Bend with FCP: 35 groups on an XL
	const cams = many.flat().filter((x) => x?.kind === "cam").map((x) => x.name);
	check("layout: 35 cams on an XL = 2 pages, every camera once, in order",
		many.length === 2 && cams.length === 35 && cams.every((c, k) => c === `Cam ${k + 1}`), JSON.stringify(cams));
	check("layout: page 1 ends with next, page 2 ends with prev",
		many[0][31]?.kind === "next" && many[1][31]?.kind === "prev" && !many[1].some((x) => x?.kind === "next"));
	const three = layoutPages(names(40), 5, 3);
	check("layout: 40 cams on 15 keys = middle pages have prev + next",
		three.length === 3 && three[1][13]?.kind === "prev" && three[1][14]?.kind === "next" && three[2].at(-1)?.kind === "prev"
		&& three.flat().filter((x) => x?.kind === "cam").length === 40, JSON.stringify(three.map((p) => p.map((x) => x?.kind?.[0] || "-").join(""))));

	const prof = buildProfile({ groups: SNET.map(([num, name]) => ({ num, name })), track: "Snetterton 200", type: 0, columns: 5, rows: 3 });
	const z = zip(prof.files);
	const back = unzipStored(z);
	const parts = profileParts(back);
	check("profile: name, model, one page", prof.name === "iRacing Kameras – Snetterton 200" && prof.pages === 1 && parts.main.Device.Model === "20GBA9901" && parts.pkg.DeviceModel === "20GBA9901" && parts.main.Version === "3.0");
	const acts = parts.pages[0].Controllers[0].Actions;
	check("profile: key per camera, row by row, our action + group setting",
		Object.keys(acts).length === 11 && acts["0,0"].Settings.group === "Nose" && acts["4,0"].Settings.group === "TV2" && acts["0,1"].Settings.group === "TV3"
		&& acts["0,2"].Settings.group === "Scenic" && acts["0,0"].UUID === "com.halvar.ircam.group" && acts["0,0"].Plugin.UUID === "com.halvar.ircam", JSON.stringify(Object.keys(acts)));
	check("profile: needs only our plugin, empty default page present", parts.pkg.RequiredPlugins.join() === "com.halvar.ircam" && !!parts.def);
	try {
		execFileSync("unzip", ["-tq", "-"], { input: z, stdio: ["pipe", "pipe", "pipe"] });
		check("profile: real unzip accepts the file", true);
	} catch (e) {
		if (e.code === "ENOENT") console.log("[SKIP] unzip not installed");
		else {
			const t = join(mkdtempSync(join(tmpdir(), "ircamz-")), "p.zip");
			writeFileSync(t, z);
			let good = false;
			try { execFileSync("unzip", ["-tq", t]); good = true; } catch { /* reported below */ }
			check("profile: real unzip accepts the file", good);
		}
	}
	const big = buildProfile({ groups: names(35), track: "The Bend", type: 2, columns: 8, rows: 4 });
	const bp = profileParts(big.files);
	check("profile XL 35 cams: 2 pages, Elgato page keys, page plugin required",
		big.pages === 2 && bp.main.Device.Model === "20GAT9902" && bp.pages[0].Controllers[0].Actions["7,3"].UUID === "com.elgato.streamdeck.page.next"
		&& bp.pages[1].Controllers[0].Actions["7,3"].UUID === "com.elgato.streamdeck.page.previous" && bp.pkg.RequiredPlugins.includes("com.elgato.streamdeck.page"));
	let err = "";
	try { buildProfile({ groups: names(5), track: "x", type: 1, columns: 3, rows: 2 }); } catch (e) { err = e.message; }
	check("profile: unknown deck -> German message", /kann ich noch nicht/.test(err), err);
	err = "";
	try { buildProfile({ groups: [], track: "x", type: 2, columns: 8, rows: 4 }); } catch (e) { err = e.message; }
	check("profile: no cameras -> German message", /Keine Kameras/.test(err), err);
}

// --- 4e. Kamera-Platz keys + "Weitere Kameras" -----------------------------------------
{
	const g = SNET.map(([num, name]) => ({ num, name }));
	check("slots: place 1 = first camera, place 4 = TV1, beyond the list = empty",
		slotGroup(g, 1)?.name === "Nose" && slotGroup(g, 4)?.name === "TV1" && slotGroup(g, 12) === null && slotGroup(g, 0) === null);
	check("slots: offset shifts every place", slotGroup(g, 1, 3)?.name === "TV1" && slotGroup(g, 3, 9) === null && slotGroup(g, 2, 9)?.name === "Scenic");
	check("slots: paging 0 -> 4 -> 8 -> 0 for 11 cameras on 4 places",
		nextOffset(0, 4, 11) === 4 && nextOffset(4, 4, 11) === 8 && nextOffset(8, 4, 11) === 0);
	check("slots: no paging when all fit / no places", nextOffset(0, 31, 11) === 0 && nextOffset(0, 0, 11) === 0);
	check("slots: more-key text", moreLines(0, 31, 35, true).join("|") === "1–31 / 35|weiter ▸"
		&& moreLines(31, 31, 35, true)[0] === "32–35 / 35" && moreLines(0, 31, 11, true).join("|") === "Alle|11 Kameras"
		&& moreLines(0, 31, 11, false)[0] === "Weitere");
	check("slots: place = setting, else position row by row",
		placeOf({ slot: 7 }, { column: 0, row: 0 }, 8) === 7 && placeOf({}, { column: 2, row: 1 }, 8) === 11 && placeOf({}, null, 8) === 1);
	const sp = buildSlotProfile({ type: 2, columns: 8, rows: 4 });
	const spp = profileParts(sp.files);
	const acts = spp.pages[0].Controllers[0].Actions;
	check("slot profile XL: places 1-31 + 'Weitere Kameras' bottom right, our plugin only",
		sp.first === 1 && sp.last === 31 && Object.keys(acts).length === 32 && acts["0,0"].Settings.slot === 1
		&& acts["6,3"].Settings.slot === 31 && acts["6,3"].UUID === "com.halvar.ircam.slot" && acts["7,3"].UUID === "com.halvar.ircam.more"
		&& spp.pkg.RequiredPlugins.join() === "com.halvar.ircam" && spp.main.Name === "iRacing Kamera-Plätze");
	const sp2 = buildSlotProfile({ type: 2, columns: 8, rows: 4, first: 32 });
	check("slot profile 'ab Platz 32' for the second deck",
		sp2.first === 32 && sp2.last === 62 && profileParts(sp2.files).pages[0].Controllers[0].Actions["0,0"].Settings.slot === 32 && /32–62/.test(sp2.name));
}

// --- 5. end to end: the built plugin + fake Stream Deck app + fake iRacing ---------
const dir = fileURLToPath(new URL("./com.halvar.ircam.sdPlugin/", import.meta.url));
if (!existsSync(join(dir, "bin/plugin.js"))) {
	console.log("[SKIP] end-to-end: run npm run build first");
} else {
	const tmp = mkdtempSync(join(tmpdir(), "ircam-"));
	const memFile = join(tmp, "mem.bin"), outFile = join(tmp, "out.jsonl"), profDir = join(tmp, "profiles");
	writeFileSync(memFile, buildMem({ groups: SNET, drivers: DRIVERS, camGroup: 12, camCar: 5 }));
	writeFileSync(outFile, "");
	const port = 48700;
	const sd = new WebSocketServer({ port });
	const titles = new Map(), images = new Map(), states = new Map(), alerts = [], toPI = [];
	let registered = 0, sock = null;
	sd.on("connection", (ws) => {
		sock = ws;
		ws.on("message", (raw) => {
			const m = JSON.parse(raw.toString());
			if (m.event === "registerPlugin") registered++;
			if (m.event === "setTitle") titles.set(m.context, m.payload.title);
			if (m.event === "setImage") images.set(m.context, decodeURIComponent(m.payload.image.split(",")[1]));
			if (m.event === "setState") states.set(m.context, m.payload.state);
			if (m.event === "showAlert") alerts.push(m.context);
			if (m.event === "sendToPropertyInspector") toPI.push(m.payload);
		});
	});
	const info = {
		application: { font: "", language: "de", platform: "windows", platformVersion: "10", version: "7.6.0" },
		plugin: { uuid: "com.halvar.ircam", version: "1.0.0.0" }, devicePixelRatio: 2, colors: {},
		devices: [{ id: "DEV", name: "Stream Deck", size: { columns: 5, rows: 3 }, type: 0 }],
	};
	let stderr = "";
	const p = spawn(process.execPath, ["bin/plugin.js", "-port", String(port), "-pluginUUID", "com.halvar.ircam", "-registerEvent", "registerPlugin", "-info", JSON.stringify(info)],
		{ cwd: dir, stdio: ["ignore", "pipe", "pipe"], env: { ...process.env, IRCAM_TEST_MEM: memFile, IRCAM_TEST_OUT: outFile, IRCAM_TEST_PROFILE_DIR: profDir } });
	p.stderr.on("data", (d) => (stderr += d));
	try {
		check("e2e: plugin registers", await waitFor(() => registered === 1), stderr.slice(0, 400));
		const key = (ctx, group) => ({ action: "com.halvar.ircam.group", context: ctx, device: "DEV",
			payload: { controller: "Keypad", coordinates: { column: 0, row: 0 }, isInMultiAction: false, settings: group == null ? {} : { group } } });
		for (const [ctx, g] of [["K-TV1", "TV1"], ["K-BLIMP", "Blimp"], ["K-DRONE", "Drone T1"], ["K-NONE", null]]) {
			sock.send(JSON.stringify({ event: "willAppear", ...key(ctx, g) }));
		}
		check("e2e: titles = group names, missing on this track marked, empty asks to choose",
			await waitFor(() => titles.get("K-TV1") === "TV1" && titles.get("K-DRONE") === "Drone T1\n–" && /wählen/.test(titles.get("K-NONE") || "")),
			JSON.stringify([...titles]));
		check("e2e: key pictures drawn: name in the picture, Blimp green, Drone crossed out",
			await waitFor(() => images.get("K-TV1")?.includes(">TV1<") && images.get("K-BLIMP")?.includes("#3ddc6a") && !images.get("K-TV1")?.includes("#3ddc6a") && images.get("K-DRONE")?.includes("#e0574f")),
			JSON.stringify([...images.keys()]));
		check("e2e: Blimp lit (on air), TV1 dark", await waitFor(() => states.get("K-BLIMP") === 1 && (states.get("K-TV1") ?? 0) === 0), JSON.stringify([...states]));

		sock.send(JSON.stringify({ event: "keyDown", ...key("K-TV1", "TV1") }));
		const sentLines = () => readFileSync(outFile, "utf8").trim().split("\n").filter(Boolean).map((l) => JSON.parse(l));
		check("e2e: TV1 press -> broadcast CamSwitchNum car #12, group 9",
			await waitFor(() => sentLines().some(([w, l]) => w === (((12 << 16) | 1) >>> 0) && l === 9)), JSON.stringify(sentLines()));
		check("e2e: TV1 lit, Blimp dark right after the press", await waitFor(() => states.get("K-TV1") === 1 && states.get("K-BLIMP") === 0));
		check("e2e: TV1 picture green after the press", await waitFor(() => images.get("K-TV1")?.includes("#3ddc6a")));
		sock.send(JSON.stringify({ event: "didReceiveSettings", ...key("K-TV1", "TV1"), payload: { ...key("K-TV1", "TV1").payload, settings: { group: "TV1", icon: "star", color: "#ff0000", label: "Haupt|Kamera" } } }));
		check("e2e: own symbol / colour / two-line text on the key", await waitFor(() => images.get("K-TV1")?.includes(">Haupt<") && images.get("K-TV1")?.includes(">Kamera<")));

		sock.send(JSON.stringify({ event: "keyDown", ...key("K-DRONE", "Drone T1") }));
		check("e2e: unknown camera -> alert on the key, nothing sent", await waitFor(() => alerts.includes("K-DRONE")) && sentLines().length === 1);

		// the sim confirms another group (someone used iRacing itself): keys follow
		writeFileSync(memFile, buildMem({ groups: SNET, drivers: DRIVERS, camGroup: 12, camCar: 5 }));
		check("e2e: camera changed in iRacing -> Blimp lit again within a poll", await waitFor(() => states.get("K-BLIMP") === 1 && states.get("K-TV1") === 0));

		sock.send(JSON.stringify({ event: "propertyInspectorDidAppear", action: "com.halvar.ircam.group", context: "K-TV1", device: "DEV" }));
		check("e2e: settings window gets the track's camera list",
			await waitFor(() => toPI.some((x) => x.connected && x.groups?.includes("Pit Lane") && x.current === "Blimp" && x.icons?.length > 10 && x.palette?.length)), JSON.stringify(toPI.at(-1)));

		sock.send(JSON.stringify({ event: "sendToPlugin", action: "com.halvar.ircam.group", context: "K-TV1", payload: { type: "makepage" } }));
		const made = () => toPI.find((x) => x.type === "made");
		check("e2e: 'Seite erstellen' -> profile written for the 15-key deck",
			await waitFor(() => made()?.ok && existsSync(made().file)) && made().cameras === 11 && made().pages === 1 && /snetterton 200/.test(made().file),
			JSON.stringify(made()) + stderr.slice(0, 300));
		if (made()?.ok) {
			const parts = profileParts(unzipStored(readFileSync(made().file)));
			check("e2e: written profile holds every camera of the track",
				Object.values(parts.pages[0].Controllers[0].Actions).map((a) => a.Settings.group).join() === SNET.map(([, n]) => n).join()
				&& parts.pages[0].Controllers[0].Actions["0,0"].Plugin.Version === "1.3.0.0");
		}

		// --- Kamera-Platz keys: 3 places + "Weitere Kameras" on the 15-key deck
		const slotKey = (ctx, settings, column, row, uuid = "com.halvar.ircam.slot") => ({ action: uuid, context: ctx, device: "DEV",
			payload: { controller: "Keypad", coordinates: { column, row }, isInMultiAction: false, settings } });
		sock.send(JSON.stringify({ event: "willAppear", ...slotKey("S1", {}, 0, 0) }));          // place 1 by position
		sock.send(JSON.stringify({ event: "willAppear", ...slotKey("S2", { slot: 2 }, 3, 2) }));
		sock.send(JSON.stringify({ event: "willAppear", ...slotKey("S3", { slot: 3 }, 4, 1) }));
		sock.send(JSON.stringify({ event: "willAppear", ...slotKey("MORE", {}, 4, 2, "com.halvar.ircam.more") }));
		check("e2e slots: places show the track's first cameras, Blimp-less places dark",
			await waitFor(() => titles.get("S1") === "Nose" && titles.get("S2") === "Gearbox" && titles.get("S3") === "Roll Bar"),
			JSON.stringify([...titles]));
		check("e2e slots: more key shows the range", await waitFor(() => titles.get("MORE") === "1–3 / 11\nweiter ▸"), titles.get("MORE"));
		sock.send(JSON.stringify({ event: "keyDown", ...slotKey("MORE", {}, 4, 2, "com.halvar.ircam.more") }));
		check("e2e slots: 'Weitere Kameras' pages every place key",
			await waitFor(() => titles.get("S1") === "TV1" && titles.get("S2") === "TV2" && titles.get("S3") === "TV3" && titles.get("MORE") === "4–6 / 11\nweiter ▸"),
			JSON.stringify([...titles]));
		const before = sentLines().length;
		sock.send(JSON.stringify({ event: "keyDown", ...slotKey("S2", { slot: 2 }, 3, 2) }));
		check("e2e slots: place 2 press -> TV2 (group 10) for car #12, key lit",
			await waitFor(() => sentLines().length === before + 1 && sentLines().at(-1)[1] === 10 && states.get("S2") === 1), JSON.stringify(sentLines()));
		for (let i = 0; i < 3; i++) sock.send(JSON.stringify({ event: "keyDown", ...slotKey("MORE", {}, 4, 2, "com.halvar.ircam.more") }));
		check("e2e slots: last page - place 3 empty, then back to the start",
			await waitFor(() => titles.get("S1") === "Nose"), JSON.stringify([...titles]));
		for (let i = 0; i < 3; i++) sock.send(JSON.stringify({ event: "keyDown", ...slotKey("MORE", {}, 4, 2, "com.halvar.ircam.more") }));
		check("e2e slots: page 4 = Gyro, Scenic, empty",
			await waitFor(() => titles.get("S1") === "Gyro" && titles.get("S2") === "Scenic" && titles.get("S3") === "" && images.get("S3")?.includes("#0b0b0d")),
			JSON.stringify([...titles]));
		const n0 = sentLines().length, a0 = alerts.length;
		sock.send(JSON.stringify({ event: "keyDown", ...slotKey("S3", { slot: 3 }, 4, 1) }));
		await sleep(400);
		check("e2e slots: empty place press does nothing", sentLines().length === n0 && alerts.length === a0);
		sock.send(JSON.stringify({ event: "sendToPlugin", action: "com.halvar.ircam.slot", context: "S2", payload: { type: "makeslots", first: 1 } }));
		const madeS = () => toPI.find((x) => x.type === "made" && x.slots);
		check("e2e slots: 'Seite mit Kamera-Plätzen' -> 14 places + more key for the 15-key deck",
			await waitFor(() => madeS()?.ok && existsSync(madeS().file)) && madeS().slots === 14 && madeS().last === 14,
			JSON.stringify(toPI.filter((x) => x.type === "made")));
	} finally {
		p.kill();
		sd.close();
	}
}

console.log(`\n${ok} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
