// CameraControl — reads iRacing's shared memory and switches camera groups by
// NAME. The memory and the window broadcast are injected (Windows: win.js,
// tests: a fake), so all logic here is testable on any OS.
import {
	CAM, MSG, ST_CONNECTED, HEADER_LEN, broadcastParams, extent, padCarNum,
	parseCameraGroups, parseCarNumbers, parseTrackName, readHeader, readSessionInfo, readVar,
	readVarHeaders, resolveGroup,
} from "./irsdk.js";

const REOPEN_MS = 2000;
// iRacing reports a new camera group a few hundred ms after the switch; until
// then the key stays lit instead of flickering back (Andreas: "the next camera
// does not go green, press again")
const PENDING_MS = 1500;

export class CameraControl {
	/**
	 * @param {{open():boolean, view(len:number):Buffer|null, close():void}} memory
	 * @param {(wParam:number, lParam:number)=>boolean} broadcast
	 */
	constructor(memory, broadcast, now = () => Date.now()) {
		this.memory = memory;
		this.broadcast = broadcast;
		this.now = now;
		this.isOpen = false;
		this.lastOpenTry = -Infinity;
		this.connected = false;
		this.groups = [];
		this.track = "";
		this.carNumbers = new Map();
		this.vars = null;
		this.varsKey = "";
		this.sessionUpdate = -1;
		this.camGroup = null;
		this.camCar = null;
		this.camState = null;
		this.pending = null;               // {num, from, until} right after a switch
		this.lastError = null;
	}

	/** Read one snapshot. Never throws. */
	poll() {
		try {
			return this._poll();
		} catch (e) {
			this.lastError = e.message;
			this._drop();
			return this.snapshot();
		}
	}

	_drop() {
		this.connected = false;
		if (this.isOpen) {
			try { this.memory.close(); } catch { /* ignore */ }
		}
		this.isOpen = false;
		this.vars = null;
		this.varsKey = "";
		this.sessionUpdate = -1;
	}

	_poll() {
		if (!this.isOpen) {
			if (this.now() - this.lastOpenTry < REOPEN_MS) return this.snapshot();
			this.lastOpenTry = this.now();
			this.isOpen = !!this.memory.open();
			if (!this.isOpen) {
				this.connected = false;
				return this.snapshot();
			}
		}
		const head = this.memory.view(HEADER_LEN);
		if (!head) { this._drop(); return this.snapshot(); }
		let h = readHeader(head);
		if (!(h.status & ST_CONNECTED) || h.numVars <= 0) {
			// the file stays mapped after iRacing quits: re-open later so a new
			// sim run (new mapping) is picked up
			this._drop();
			this.lastOpenTry = this.now();
			return this.snapshot();
		}
		const buf = this.memory.view(extent(h));
		if (!buf) { this._drop(); return this.snapshot(); }
		h = readHeader(buf);
		const key = `${h.varHeaderOffset}:${h.numVars}`;
		if (!this.vars || key !== this.varsKey) {
			this.vars = readVarHeaders(buf, h);
			this.varsKey = key;
		}
		if (h.sessionInfoUpdate !== this.sessionUpdate) {
			const yaml = readSessionInfo(buf, h);
			const groups = parseCameraGroups(yaml);
			if (groups.length) {                      // a half-written string has none: keep the old
				this.groups = groups;
				this.carNumbers = parseCarNumbers(yaml);
				this.track = parseTrackName(yaml);
				this.sessionUpdate = h.sessionInfoUpdate;
			}
		}
		this.camGroup = readVar(buf, h, this.vars, "CamGroupNumber");
		const p = this.pending;
		if (p) {
			if (this.camGroup === p.num || this.now() > p.until || this.camGroup !== p.from) this.pending = null;
			else this.camGroup = p.num;                      // sim not there yet: keep the target
		}
		this.camCar = readVar(buf, h, this.vars, "CamCarIdx");
		this.camState = readVar(buf, h, this.vars, "CamCameraState");
		this.connected = true;
		this.lastError = null;
		return this.snapshot();
	}

	snapshot() {
		const cur = this.connected ? this.groups.find((g) => g.num === this.camGroup) || null : null;
		return { connected: this.connected, groups: this.groups.slice(), track: this.track, current: cur, error: this.lastError };
	}

	/** Is the group with this NAME the one on air? */
	isActive(name) {
		if (!this.connected) return false;
		const g = resolveGroup(name, this.groups);
		return !!g && g.num === this.camGroup;
	}

	_send(msg, v1, v2, v3) {
		const [w, l] = broadcastParams(msg, v1, v2, v3);
		return this.broadcast(w, l);
	}

	/** Switch to the camera group with this name; the car on camera stays. */
	switchTo(name) {
		if (!this.connected) return { ok: false, reason: "iRacing nicht verbunden" };
		const g = resolveGroup(name, this.groups);
		if (!g) return { ok: false, reason: `Kamera "${name}" gibt es auf dieser Strecke nicht` };
		return this.switchToGroup(g);
	}

	/** Switch to this group object ({num, name} from the session); the car on camera stays. */
	switchToGroup(g) {
		if (!this.connected) return { ok: false, reason: "iRacing nicht verbunden" };
		if (!g || !this.groups.some((x) => x.num === g.num)) return { ok: false, reason: "Kamera gibt es auf dieser Strecke nicht" };
		// iRacing's own "most exciting" auto shot would take the camera straight
		// back: clear it (only when on, never touching the cam tool / UI bits)
		if (Number.isInteger(this.camState) && (this.camState & CAM.AUTO_SHOT)) {
			const state = (this.camState & CAM.CHANGEABLE) & ~(CAM.AUTO_SHOT | CAM.TOOL);
			this._send(MSG.CamSetState, state, 0, 0);
		}
		const num = Number.isInteger(this.camCar) && this.camCar >= 0 ? this.carNumbers.get(this.camCar) : null;
		const padded = num != null ? padCarNum(num) : null;
		const sent = padded != null
			? this._send(MSG.CamSwitchNum, padded, g.num, 0)
			: this._send(MSG.CamSwitchPos, 1, g.num, 0);      // no car known: the leader
		if (sent === false) return { ok: false, reason: "Nachricht an iRacing fehlgeschlagen" };
		if (g.num !== this.camGroup) this.pending = { num: g.num, from: this.camGroup, until: this.now() + PENDING_MS };
		this.camGroup = g.num;                               // shown at once, the next poll confirms
		return { ok: true, group: g };
	}
}
