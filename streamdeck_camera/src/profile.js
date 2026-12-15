// Stream Deck page with EVERY camera of the loaded track (Thomas, 11.12.2026:
// "nicht alle Kameras von Hand einrichten"). A plugin cannot put keys into an
// existing profile, so we write a .streamDeckProfile file (the same zip an
// export from the app makes) and open it: the app asks to import it as a new
// profile "iRacing Kameras – <track>", one "Kameragruppe" key per camera group
// in iRacing's order, more pages when the deck is too small. After the import
// it is a normal profile: delete / move keys as you like. Pure functions.
//
// Format copied from Thomas's exports (app 7.6, XLlinks / XLrechts):
//   package.json                                   {DeviceModel, RequiredPlugins ...}
//   Profiles/<P>.sdProfile/manifest.json            {Device, Name, Pages{Default, Pages[]}, Version "3.0"}
//   Profiles/<P>.sdProfile/Profiles/<PAGE>/manifest.json   {Controllers:[{Actions:{"col,row": action}, Type:"Keypad"}]}
// Folder names are the UUIDs in upper case, the manifests list them lower case.
import { randomUUID } from "node:crypto";

// Elgato model numbers by SDK device type + key count. Only the ones we know
// for sure (XL from Thomas's exports, MK.2 from Elgato's hardware table); any
// other deck gets a clear "not supported yet" instead of a broken import.
const MODELS = [
	{ type: 2, keys: 32, model: "20GAT9902", label: "Stream Deck XL" },
	{ type: 0, keys: 15, model: "20GBA9901", label: "Stream Deck MK.2" },
];

// Elgato's own page keys (Stream Deck 6.5+ "Pages")
const PAGE_ACTIONS = {
	next: { Name: "Next Page", UUID: "com.elgato.streamdeck.page.next" },
	prev: { Name: "Previous Page", UUID: "com.elgato.streamdeck.page.previous" },
};

/** Model for this deck, or null when we cannot build a profile for it. */
export function modelFor(type, columns, rows) {
	return MODELS.find((m) => m.type === type && m.keys === columns * rows) || null;
}

/**
 * Split the groups over pages of columns x rows keys. A page that is not the
 * last ends with "next page", a page that is not the first has "previous page"
 * before it. Returns [[{kind:"cam", name} | {kind:"next"|"prev"} | null ...] ...]
 * in key order (row by row).
 */
export function layoutPages(names, columns, rows) {
	const keys = columns * rows;
	if (names.length <= keys) return [names.map((name) => ({ kind: "cam", name }))];
	const pages = [];
	let i = 0;
	while (i < names.length) {
		const first = pages.length === 0;
		const navs = first ? 1 : 2;                       // prev (+ next unless it is the last)
		let room = keys - navs;
		const left = names.length - i;
		const last = !first && left <= keys - 1;          // fits with "prev" only
		if (last) room = keys - 1;
		const page = new Array(keys).fill(null);
		names.slice(i, i + room).forEach((name, k) => (page[k] = { kind: "cam", name }));
		i += Math.min(room, left);
		if (!first) page[last ? keys - 1 : keys - 2] = { kind: "prev" };
		if (!last) page[keys - 1] = { kind: "next" };
		pages.push(page);
	}
	return pages;
}

const OUR_PLUGIN = (version) => ({ Name: "iRacing Kamera", UUID: "com.halvar.ircam", Version: version });

function keyAction(slot, version) {
	if (slot.kind === "cam") {
		return {
			ActionID: randomUUID(), LinkedTitle: true, Name: "Kameragruppe",
			Plugin: OUR_PLUGIN(version),
			Resources: null, Settings: { group: slot.name, icon: "", color: "", label: "" },
			State: 0, States: [{}, {}], UUID: "com.halvar.ircam.group",
		};
	}
	if (slot.kind === "slot") {
		return {
			ActionID: randomUUID(), LinkedTitle: true, Name: "Kamera-Platz",
			Plugin: OUR_PLUGIN(version),
			Resources: null, Settings: { slot: slot.n }, State: 0, States: [{}, {}], UUID: "com.halvar.ircam.slot",
		};
	}
	if (slot.kind === "more") {
		return {
			ActionID: randomUUID(), LinkedTitle: true, Name: "Weitere Kameras",
			Plugin: OUR_PLUGIN(version),
			Resources: null, Settings: {}, State: 0, States: [{}], UUID: "com.halvar.ircam.more",
		};
	}
	const p = PAGE_ACTIONS[slot.kind];
	return {
		ActionID: randomUUID(), LinkedTitle: true, Name: p.Name,
		Plugin: { Name: "Pages", UUID: "com.elgato.streamdeck.page", Version: "1.0" },
		Resources: null, Settings: {}, State: 0, States: [{}], UUID: p.UUID,
	};
}

/** File name part from the track: no characters Windows refuses. */
export function safeName(s) {
	return String(s || "").replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 60) || "Strecke";
}

/** Zip entries of one profile: [[path, string]]. pages = [[slot|null ...] ...] row by row. */
function packProfile({ name, m, pages, columns, version, required }) {
	const prof = randomUUID();
	const pageIds = pages.map(() => randomUUID());
	const defaultPage = randomUUID();                  // the app keeps an empty default page too
	const root = `Profiles/${prof.toUpperCase()}.sdProfile`;
	const files = [];
	files.push(["package.json", JSON.stringify({
		AppVersion: "7.6.0.23012", DeviceModel: m.model, DeviceSettings: null, FormatVersion: 1,
		OSType: "Windows", OSVersion: "10.0", RequiredPlugins: required,
	})]);
	files.push([`${root}/manifest.json`, JSON.stringify({
		Device: { Model: m.model, UUID: randomUUID() }, Name: name,
		Pages: { Current: "00000000-0000-0000-0000-000000000000", Default: defaultPage, Pages: pageIds },
		Version: "3.0",
	})]);
	pages.forEach((page, p) => {
		const actions = {};
		page.forEach((slot, k) => {
			if (slot) actions[`${k % columns},${Math.floor(k / columns)}`] = keyAction(slot, version);
		});
		files.push([`${root}/Profiles/${pageIds[p].toUpperCase()}/manifest.json`,
			JSON.stringify({ Controllers: [{ Actions: actions, Type: "Keypad" }], Icon: "", Name: "" })]);
	});
	files.push([`${root}/Profiles/${defaultPage.toUpperCase()}/manifest.json`,
		JSON.stringify({ Controllers: [{ Actions: null, Type: "Keypad" }], Icon: "", Name: "" })]);
	return files;
}

function deckModel(type, columns, rows) {
	const m = modelFor(type, columns, rows);
	if (!m) throw new Error(`Dieses Gerät (Typ ${type}, ${columns}×${rows} Tasten) kann ich noch nicht – nur Stream Deck XL und MK.2 (15 Tasten).`);
	return m;
}

/**
 * The profile for this deck: {name, model, pages, files: [[path, string]]}.
 * Throws an Error with a German message when it cannot be built.
 */
export function buildProfile({ groups, track, type, columns, rows, version = "1.3.0.0" }) {
	const names = (groups || []).map((g) => (typeof g === "string" ? g : g.name)).filter(Boolean);
	if (!names.length) throw new Error("Keine Kameras – ist iRacing in einer Session?");
	const m = deckModel(type, columns, rows);
	const name = `iRacing Kameras – ${safeName(track)}`;
	const pages = layoutPages(names, columns, rows);
	const files = packProfile({ name, m, pages, columns, version,
		required: ["com.halvar.ircam", ...(pages.length > 1 ? ["com.elgato.streamdeck.page"] : [])] });
	return { name, model: m.label, pages: pages.length, cameras: names.length, files };
}

/**
 * One page of "Kamera-Platz" keys (first, first+1 ...) for this deck, the last
 * key = "Weitere Kameras". Needs no iRacing: the keys fill themselves per track.
 * Copy them into any page (e.g. the iRacing page the scene switcher opens).
 */
export function buildSlotProfile({ type, columns, rows, first = 1, version = "1.3.0.0" }) {
	const m = deckModel(type, columns, rows);
	const keys = columns * rows;
	const start = Math.max(1, Math.floor(Number(first) || 1));
	const page = Array.from({ length: keys }, (_, k) => (k === keys - 1 ? { kind: "more" } : { kind: "slot", n: start + k }));
	const last = start + keys - 2;
	const name = start === 1 ? "iRacing Kamera-Plätze" : `iRacing Kamera-Plätze ${start}–${last}`;
	const files = packProfile({ name, m, pages: [page], columns, version, required: ["com.halvar.ircam"] });
	return { name, model: m.label, pages: 1, slots: keys - 1, first: start, last, files };
}

// --- a plain zip (stored, no compression) - no extra package -------------------
const CRC_TABLE = (() => {
	const t = new Uint32Array(256);
	for (let n = 0; n < 256; n++) {
		let c = n;
		for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
		t[n] = c >>> 0;
	}
	return t;
})();

export function crc32(buf) {
	let c = 0xffffffff;
	for (const b of buf) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
	return (c ^ 0xffffffff) >>> 0;
}

/** [[path, string|Buffer]] -> zip Buffer (method 0 = stored, UTF-8 names). */
export function zip(files) {
	const locals = [], central = [];
	let offset = 0;
	for (const [path, data] of files) {
		const name = Buffer.from(path, "utf8");
		const body = Buffer.isBuffer(data) ? data : Buffer.from(String(data), "utf8");
		const crc = crc32(body);
		const lh = Buffer.alloc(30);
		lh.writeUInt32LE(0x04034b50, 0); lh.writeUInt16LE(20, 4); lh.writeUInt16LE(0x0800, 6);
		lh.writeUInt16LE(0, 8); lh.writeUInt16LE(0, 10); lh.writeUInt16LE(0x21, 12);
		lh.writeUInt32LE(crc, 14); lh.writeUInt32LE(body.length, 18); lh.writeUInt32LE(body.length, 22);
		lh.writeUInt16LE(name.length, 26); lh.writeUInt16LE(0, 28);
		locals.push(lh, name, body);
		const ch = Buffer.alloc(46);
		ch.writeUInt32LE(0x02014b50, 0); ch.writeUInt16LE(20, 4); ch.writeUInt16LE(20, 6); ch.writeUInt16LE(0x0800, 8);
		ch.writeUInt16LE(0, 10); ch.writeUInt16LE(0, 12); ch.writeUInt16LE(0x21, 14);
		ch.writeUInt32LE(crc, 16); ch.writeUInt32LE(body.length, 20); ch.writeUInt32LE(body.length, 24);
		ch.writeUInt16LE(name.length, 28); ch.writeUInt32LE(offset, 42);
		central.push(ch, name);
		offset += 30 + name.length + body.length;
	}
	const cd = Buffer.concat(central);
	const end = Buffer.alloc(22);
	end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(files.length, 8); end.writeUInt16LE(files.length, 10);
	end.writeUInt32LE(cd.length, 12); end.writeUInt32LE(offset, 16);
	return Buffer.concat([...locals, cd, end]);
}
