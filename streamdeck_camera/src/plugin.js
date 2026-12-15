// iRacing Kamera — one key per camera group (TV1, Blimp, Gyro ...), chosen by
// NAME. The plugin reads iRacing itself (shared memory) and switches with
// iRacing's own broadcast message — no overlays, no ATVO needed.
//
// Why by name: group NUMBERS differ per track / camera file and can shift with
// a sim update (December 2026: Andreas' camera keys of another plugin stopped
// working while "most exciting" and name-based ATVO hotkeys still did).
//
// Key: title = the group, state 1 (lit) while that group is on air.
// Settings (property inspector ui/camera.html): {group: "TV1"}.
//
// 1.3.0 "Kamera-Platz" (com.halvar.ircam.slot, settings {slot: n}, ui/slot.html):
// the key shows the camera at place n of the loaded track (iRacing's order),
// so one page of these keys fits every track. "Weitere Kameras"
// (com.halvar.ircam.more) pages ALL place keys by the number of places.
import streamDeck, { SingletonAction } from "@elgato/streamdeck";
import { CameraControl } from "./camera.js";
import { resolveGroup } from "./irsdk.js";
import { ICONS, PALETTE, dataUrl, iconSvg, keyStyle, renderKey } from "./keyimage.js";
import { buildProfile, buildSlotProfile, safeName, zip } from "./profile.js";
import { moreLines, nextOffset, placeOf, slotGroup } from "./slots.js";
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const log = streamDeck.logger;
const POLL_MS = 250;
const ACTION_UUID = "com.halvar.ircam.group";
const SLOT_UUID = "com.halvar.ircam.slot";
const MORE_UUID = "com.halvar.ircam.more";
const PLUGIN_VERSION = "1.3.0.0";

let control;
if (process.env.IRCAM_TEST_MEM) {
	// test hook (test_plugin.mjs): iRacing's memory from a file, broadcasts
	// appended to a file - never set in the Stream Deck app
	const fs = await import("node:fs");
	const memFile = process.env.IRCAM_TEST_MEM, outFile = process.env.IRCAM_TEST_OUT;
	control = new CameraControl({
		open: () => fs.existsSync(memFile),
		view: (len) => { const b = fs.readFileSync(memFile); return b.length >= len ? b.subarray(0, len) : null; },
		close() {},
	}, (w, l) => { fs.appendFileSync(outFile, JSON.stringify([w, l]) + "\n"); return true; });
} else if (process.platform === "win32") {
	const { createWindowsMemory, createWindowsBroadcast } = await import("./win.js");
	control = new CameraControl(createWindowsMemory(), createWindowsBroadcast());
} else {
	// not a Windows PC: no iRacing - the keys just say so
	control = new CameraControl({ open: () => false, view: () => null, close() {} }, () => false);
}

let snap = control.snapshot();
const shown = new Map();          // action id -> {title, state}

function groupOf(settings) {
	return String(settings?.group || "").trim();
}

function keyLook(settings) {
	const name = groupOf(settings);
	if (!name) {
		const look = { title: "Kamera\nwählen", state: 0 };
		look.image = dataUrl(renderKey({ icon: "camera", color: "#9aa0aa", lines: ["Kamera", "wählen"] }));
		return look;
	}
	const st = keyStyle(settings, name);
	let missing = false, state = 0;
	if (snap.connected) {
		if (!resolveGroup(name, snap.groups)) missing = true;      // not on this track
		else state = control.isActive(name) ? 1 : 0;
	}
	// the title stays the camera name (tests / logs); the picture carries the text
	return { title: missing ? `${name}\n–` : name, state,
		image: dataUrl(renderKey({ ...st, active: state === 1, missing })) };
}

async function paint(action, settings, lookFn = keyLook) {
	const look = lookFn(settings);
	const last = shown.get(action.id) || {};
	if (last.title !== look.title) await action.setTitle(look.title).catch(() => {});
	if (last.image !== look.image) await action.setImage(look.image).catch(() => {});
	if (last.state !== look.state && action.isKey?.() !== false) await action.setState(look.state).catch(() => {});
	shown.set(action.id, look);
}

// symbols for the picker in the settings window (sent once per window)
const ICON_LIST = Object.entries(ICONS).map(([id, ic]) => ({ id, label: ic.label, svg: iconSvg(id) }));

function uiPayload(settings, withIcons = false) {
	return {
		type: "state",
		connected: snap.connected,
		groups: snap.groups.map((g) => g.name),
		current: snap.current?.name || null,
		track: snap.track || "",
		group: groupOf(settings),
		icon: settings?.icon || "",
		color: settings?.color || "",
		label: settings?.label || "",
		error: snap.error,
		...(withIcons ? { icons: ICON_LIST, palette: PALETTE } : {}),
	};
}

class GroupAction extends SingletonAction {
	manifestId = ACTION_UUID;
	settings = new Map();         // action id -> settings

	async onWillAppear(ev) {
		this.settings.set(ev.action.id, ev.payload.settings || {});
		shown.delete(ev.action.id);
		await paint(ev.action, ev.payload.settings);
	}

	onWillDisappear(ev) {
		this.settings.delete(ev.action.id);
		shown.delete(ev.action.id);
	}

	async onDidReceiveSettings(ev) {
		this.settings.set(ev.action.id, ev.payload.settings || {});
		await paint(ev.action, ev.payload.settings);
		await streamDeck.ui.sendToPropertyInspector(uiPayload(ev.payload.settings)).catch(() => {});
	}

	async onPropertyInspectorDidAppear(ev) {
		await streamDeck.ui.sendToPropertyInspector(uiPayload(this.settings.get(ev.action.id), true)).catch(() => {});
	}

	async onKeyDown(ev) {
		const settings = ev.payload.settings || {};
		const name = groupOf(settings);
		snap = control.poll();
		const r = name ? control.switchTo(name) : { ok: false, reason: "keine Kamera gewählt" };
		if (!r.ok) {
			log.warn(`key ${name || "(leer)"}: ${r.reason}`);
			await ev.action.showAlert();
			return;
		}
		log.info(`camera -> ${r.group.name} (#${r.group.num})`);
		snap = control.snapshot();
		shown.delete(ev.action.id);          // paint the pressed key afresh in any case
		await this.repaint();
	}

	async repaint() {
		for (const a of this.actions) await paint(a, this.settings.get(a.id));
	}
}

const action = new GroupAction();
streamDeck.actions.registerAction(action);

// --- Kamera-Platz + Weitere Kameras ----------------------------------------------
let slotOffset = 0;                   // shared by every place key: 0 = first page
const places = new Map();             // action id -> place number

function emptyKey(place) {
	return `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">`
		+ `<rect width="144" height="144" rx="18" fill="#0b0b0d"/>`
		+ `<text x="72" y="82" font-size="22" font-weight="700" text-anchor="middle" fill="#2a2a30" font-family="Segoe UI,Arial,sans-serif">${place}</text></svg>`;
}

function slotLook(place) {
	if (!snap.connected) {
		return { title: `Platz ${place}`, state: 0,
			image: dataUrl(renderKey({ icon: "camera", color: "#9aa0aa", lines: ["Platz", String(place)] })) };
	}
	const g = slotGroup(snap.groups, place, slotOffset);
	if (!g) return { title: "", state: 0, image: dataUrl(emptyKey(place + slotOffset)) };
	const state = snap.current?.num === g.num ? 1 : 0;
	return { title: g.name, state, image: dataUrl(renderKey({ ...keyStyle({}, g.name), active: state === 1 })) };
}

function pageSize() {
	let n = 0;
	for (const p of places.values()) n = Math.max(n, p);
	return n;
}

function moreLook() {
	const lines = moreLines(slotOffset, pageSize(), snap.groups.length, snap.connected);
	const paging = snap.connected && snap.groups.length > pageSize() && pageSize() > 0;
	return { title: lines.join("\n"), state: 0,
		image: dataUrl(renderKey({ icon: "text", color: paging ? "#ffffff" : "#6a6e76", lines })) };
}

function slotPayload(place) {
	const g = snap.connected ? slotGroup(snap.groups, place, slotOffset) : null;
	return { type: "slot", connected: snap.connected, track: snap.track || "", count: snap.groups.length,
		place, offset: slotOffset, camera: g?.name || null, error: snap.error };
}

class SlotAction extends SingletonAction {
	manifestId = SLOT_UUID;
	keys = new Map();             // action id -> {settings, coordinates, columns}

	placeFor(id) { return places.get(id) || 1; }

	remember(ev, settings) {
		const k = this.keys.get(ev.action.id) || {};
		if (ev.action.coordinates) k.coordinates = ev.action.coordinates;
		if (ev.action.device?.size?.columns) k.columns = ev.action.device.size.columns;
		k.settings = settings || {};
		this.keys.set(ev.action.id, k);
		places.set(ev.action.id, placeOf(k.settings, k.coordinates, k.columns));
	}

	async onWillAppear(ev) {
		this.remember(ev, ev.payload.settings);
		shown.delete(ev.action.id);
		await repaintAll();
	}

	onWillDisappear(ev) {
		this.keys.delete(ev.action.id);
		places.delete(ev.action.id);
		shown.delete(ev.action.id);
	}

	async onDidReceiveSettings(ev) {
		this.remember(ev, ev.payload.settings);
		await repaintAll();
		await streamDeck.ui.sendToPropertyInspector(slotPayload(this.placeFor(ev.action.id))).catch(() => {});
	}

	async onPropertyInspectorDidAppear(ev) {
		await streamDeck.ui.sendToPropertyInspector(slotPayload(this.placeFor(ev.action.id))).catch(() => {});
	}

	async onKeyDown(ev) {
		snap = control.poll();
		if (!snap.connected) { await ev.action.showAlert(); return; }
		const g = slotGroup(snap.groups, this.placeFor(ev.action.id), slotOffset);
		if (!g) return;                                  // empty place: nothing to do
		const r = control.switchToGroup(g);
		if (!r.ok) { log.warn(`place ${this.placeFor(ev.action.id)}: ${r.reason}`); await ev.action.showAlert(); return; }
		log.info(`camera -> ${g.name} (#${g.num}, place ${this.placeFor(ev.action.id) + slotOffset})`);
		snap = control.snapshot();
		shown.delete(ev.action.id);
		await repaintAll();
	}

	async repaint() {
		for (const a of this.actions) await paint(a, this.placeFor(a.id), slotLook);
	}
}

class MoreAction extends SingletonAction {
	manifestId = MORE_UUID;

	async onWillAppear(ev) {
		shown.delete(ev.action.id);
		await paint(ev.action, null, moreLook);
	}

	onWillDisappear(ev) { shown.delete(ev.action.id); }

	async onKeyDown(ev) {
		snap = control.poll();
		if (!snap.connected) { await ev.action.showAlert(); return; }
		slotOffset = nextOffset(slotOffset, pageSize(), snap.groups.length);
		log.info(`place keys: offset ${slotOffset} (${pageSize()} places, ${snap.groups.length} cameras)`);
		await repaintAll();
	}

	async repaint() {
		for (const a of this.actions) await paint(a, null, moreLook);
	}
}

const slotAction = new SlotAction();
const moreAction = new MoreAction();
streamDeck.actions.registerAction(slotAction);
streamDeck.actions.registerAction(moreAction);

async function repaintAll() {
	await action.repaint();
	await slotAction.repaint();
	await moreAction.repaint();
}

function writeProfile(prof, fileName) {
	const dir = process.env.IRCAM_TEST_PROFILE_DIR || join(homedir(), "Documents", "iRacing Kamera");
	mkdirSync(dir, { recursive: true });
	const file = join(dir, `${fileName}.streamDeckProfile`);
	writeFileSync(file, zip(prof.files));
	if (!process.env.IRCAM_TEST_PROFILE_DIR && process.platform === "win32") {
		// like a double click: the Stream Deck app is the handler for the file type
		spawn("cmd.exe", ["/c", "start", "", file], { detached: true, stdio: "ignore", windowsHide: true }).unref();
	}
	return file;
}

// "Seite mit allen Kameras": a .streamDeckProfile for THIS deck and track,
// saved under Documents\iRacing Kamera and opened -> the app asks to import it
function makePage(dev) {
	snap = control.poll();
	if (!snap.connected) throw new Error("iRacing nicht verbunden – erst in eine Session gehen.");
	const prof = buildProfile({ groups: snap.groups, track: snap.track, type: dev?.type,
		columns: dev?.size?.columns, rows: dev?.size?.rows, version: PLUGIN_VERSION });
	const file = writeProfile(prof, `Kameras ${safeName(snap.track)}`);
	log.info(`profile ${prof.name}: ${prof.cameras} cameras, ${prof.pages} page(s), ${prof.model} -> ${file}`);
	return { ...prof, files: undefined, file };
}

// "Seite mit Kamera-Plätzen": place keys first.. + "Weitere Kameras" (no iRacing needed)
function makeSlots(dev, first) {
	const prof = buildSlotProfile({ type: dev?.type, columns: dev?.size?.columns, rows: dev?.size?.rows,
		first, version: PLUGIN_VERSION });
	const file = writeProfile(prof, safeName(prof.name));
	log.info(`profile ${prof.name}: places ${prof.first}-${prof.last}, ${prof.model} -> ${file}`);
	return { ...prof, files: undefined, file };
}

// the property inspector asks for the current list (button "Neu laden")
streamDeck.ui.onSendToPlugin(async (ev) => {
	const t = ev.payload?.type;
	if (t === "makepage" || t === "makeslots") {
		let reply;
		try {
			reply = { type: "made", ok: true, ...(t === "makepage" ? makePage(ev.action.device) : makeSlots(ev.action.device, ev.payload.first)) };
		} catch (e) {
			log.warn(`profile: ${e.message}`);
			reply = { type: "made", ok: false, reason: e.message };
		}
		await streamDeck.ui.sendToPropertyInspector(reply).catch(() => {});
		return;
	}
	if (t === "refresh") {
		snap = control.poll();
		const payload = ev.action.manifestId === SLOT_UUID
			? slotPayload(slotAction.placeFor(ev.action.id))
			: uiPayload(await ev.action.getSettings(), true);
		await streamDeck.ui.sendToPropertyInspector(payload).catch(() => {});
	}
});

let wasConnected = null, lastGroups = "";
setInterval(async () => {
	snap = control.poll();
	if (snap.connected !== wasConnected) {
		log.info(snap.connected ? `iRacing verbunden, ${snap.groups.length} Kameragruppen` : "iRacing nicht verbunden");
		wasConnected = snap.connected;
	}
	const names = snap.groups.map((g) => g.name).join("|");
	if (names !== lastGroups) {          // new track: refresh an open settings window too
		lastGroups = names;
		slotOffset = 0;                  // new track: place keys start at the first camera again
		shown.clear();
		await streamDeck.ui.sendToPropertyInspector({ ...uiPayload({}), type: "groups" }).catch(() => {});
	}
	await repaintAll();
}, POLL_MS);

await streamDeck.connect();
log.info(`iRacing Kamera gestartet (${ACTION_UUID})`);
