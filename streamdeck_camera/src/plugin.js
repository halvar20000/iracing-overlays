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
import streamDeck, { SingletonAction } from "@elgato/streamdeck";
import { CameraControl } from "./camera.js";
import { resolveGroup } from "./irsdk.js";
import { ICONS, PALETTE, dataUrl, iconSvg, keyStyle, renderKey } from "./keyimage.js";

const log = streamDeck.logger;
const POLL_MS = 250;
const ACTION_UUID = "com.halvar.ircam.group";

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

async function paint(action, settings) {
	const look = keyLook(settings);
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

// the property inspector asks for the current list (button "Neu laden")
streamDeck.ui.onSendToPlugin(async (ev) => {
	if (ev.payload?.type === "refresh") {
		snap = control.poll();
		await streamDeck.ui.sendToPropertyInspector(uiPayload(await ev.action.getSettings(), true)).catch(() => {});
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
		for (const a of action.actions) shown.delete(a.id);
		await streamDeck.ui.sendToPropertyInspector({ ...uiPayload({}), type: "groups" }).catch(() => {});
	}
	await action.repaint();
}, POLL_MS);

await streamDeck.connect();
log.info(`iRacing Kamera gestartet (${ACTION_UUID})`);
