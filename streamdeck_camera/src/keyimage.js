// Key pictures, drawn by the plugin as SVG (Andreas, 10.12.2026: every key
// looked the same, "Curva del Serraglio" could not be found among 30 keys).
// Symbol in the upper half, the name in up to two lines below, own colour per
// key; style "text" = no symbol, big coloured text on a neutral key. On air =
// green background + green frame. Pure functions, no Stream Deck import.

const S = 144;                         // Stream Deck key size (SVG scales)

// line-art symbols in a 48 x 48 box, drawn with stroke = the key colour
export const ICONS = {
	camera: { label: "Kamera", svg: '<rect x="5" y="15" width="38" height="25" rx="4"/><circle cx="24" cy="27.5" r="8"/><path d="M16 15l3-6h10l3 6"/>' },
	tv: { label: "TV", svg: '<rect x="5" y="9" width="38" height="26" rx="3"/><path d="M17 42h14M24 35v7"/><text x="24" y="27" font-size="13" text-anchor="middle" stroke="none" fill="currentColor" font-weight="800">TV</text>' },
	drone: { label: "Drohne", svg: '<circle cx="11" cy="11" r="6"/><circle cx="37" cy="11" r="6"/><circle cx="11" cy="37" r="6"/><circle cx="37" cy="37" r="6"/><path d="M15 15l18 18M33 15L15 33"/><rect x="19" y="19" width="10" height="10" rx="2"/>' },
	heli: { label: "Helikopter", svg: '<path d="M6 9h32M22 9v6"/><path d="M12 22c0-4 4-7 10-7s12 3 12 9-5 9-11 9H18c-4 0-6-3-6-6z"/><path d="M34 24h10M44 20v8M18 33l-2 6M28 33l2 6M12 39h22"/>' },
	blimp: { label: "Blimp", svg: '<ellipse cx="22" cy="20" rx="17" ry="9"/><path d="M38 20l7-6v12z"/><rect x="17" y="30" width="10" height="5" rx="1"/><path d="M20 29v1M24 29v1"/>' },
	car: { label: "Auto", svg: '<path d="M4 31v-5l5-2 6-8h15l8 8 6 1v6z"/><circle cx="13" cy="32" r="4"/><circle cx="35" cy="32" r="4"/><path d="M17 17l-3 7h20l-5-7"/>' },
	chase: { label: "Verfolger", svg: '<path d="M14 31v-5l4-2 5-7h12l6 7 4 1v6z"/><circle cx="21" cy="32" r="3.5"/><circle cx="39" cy="32" r="3.5"/><path d="M2 20h9M4 26h7M2 32h6"/>' },
	cockpit: { label: "Cockpit / Lenkrad", svg: '<circle cx="24" cy="24" r="18"/><circle cx="24" cy="24" r="5"/><path d="M6 22h13M29 22h13M24 29v13"/>' },
	helmet: { label: "Helm", svg: '<path d="M7 31c0-14 8-22 19-22 9 0 15 7 15 16v8H17l-4 4H7z"/><path d="M22 20h18v8H22z"/>' },
	gyro: { label: "Gyro / Ziel", svg: '<circle cx="24" cy="24" r="16"/><circle cx="24" cy="24" r="5"/><path d="M24 2v10M24 36v10M2 24h10M36 24h10"/>' },
	pit: { label: "Box / Werkzeug", svg: '<path d="M30 6a9 9 0 0 0-9 12L7 32a4 4 0 0 0 6 6l14-14a9 9 0 0 0 12-9l-6 5-5-1-1-5z"/>' },
	flag: { label: "Zielflagge", svg: '<path d="M9 44V5"/><path d="M9 7h30v20H9"/><path d="M9 7h7.5v5H9zM24 7h7.5v5H24zM16.5 12H24v5h-7.5zM31.5 12H39v5h-7.5zM9 17h7.5v5H9zM24 17h7.5v5H24zM16.5 22H24v5h-7.5zM31.5 22H39v5h-7.5z" fill="currentColor"/>' },
	curve: { label: "Kurve", svg: '<path d="M10 44V30c0-8 6-12 14-12h6c6 0 9-4 9-9V4"/><path d="M33 9l6-6 6 6"/><path d="M20 44V31c0-3 2-5 5-5h5" stroke-dasharray="3 3"/>' },
	chicane: { label: "Schikane", svg: '<path d="M14 44V34l20-12V4"/><path d="M28 9l6-6 6 6"/><path d="M8 26h6M34 34h6"/>' },
	straight: { label: "Gerade", svg: '<path d="M14 44L20 4M34 44L28 4"/><path d="M24 40v-6M24 28v-6M24 16v-6"/>' },
	eye: { label: "Auge / Szene", svg: '<path d="M3 24s8-13 21-13 21 13 21 13-8 13-21 13S3 24 3 24z"/><circle cx="24" cy="24" r="6"/>' },
	mountain: { label: "Landschaft", svg: '<path d="M2 40l14-20 9 12 6-8 15 16z"/><circle cx="36" cy="11" r="4"/>' },
	tower: { label: "Turm", svg: '<path d="M18 44l3-28h6l3 28M14 16h20l-3-8H17z"/><path d="M20 30h8"/>' },
	star: { label: "Stern", svg: '<path d="M24 4l6 13 14 1-11 9 4 14-13-8-13 8 4-14L4 18l14-1z"/>' },
	text: { label: "Nur Text", svg: "" },
};

// colours offered in the settings window (any #rrggbb works)
export const PALETTE = ["#ffffff", "#4da3ff", "#ff9f1a", "#b57cff", "#3ddcd2", "#ffd23f", "#ff5c8a", "#ff4b3e", "#8be04e", "#9aa0aa"];

// order matters: the first match wins. Names checked against every camera
// group of the FCP pack (custom_cameras_2/, 109 tracks) - FCP spells
// "Variente", the start camera is "Starter Cam" / "Start Cam" / "S/F Line".
const AUTO_ICON = [
	[/drone|drohne/, "drone"], [/chopper|heli/, "heli"], [/blimp/, "blimp"],
	[/chase/, "chase"], [/cockpit|wheel|lenkrad/, "cockpit"], [/gyro/, "gyro"],
	[/pit/, "pit"], [/scenic|sky|sunset|mt\.? |hill cam/, "mountain"], [/tv/, "tv"],
	[/start|grid|finish|s\/?f\b|flag|formation|ziel/, "flag"],
	[/varian?te|varien?te|chicane|schikane|esses|bus ?stop|(^|[ -])s$/, "chicane"],
	[/turn|curv|kurve|courbe|corner|lesmo|ascari|parab|hairpin|kehre|virage|bend|bogen|horseshoe|kink|corkscrew|loop|entry|exit|t\d/, "curve"],
	[/straight|gerade|rettifilo|stre?tch|backst/, "straight"],
	[/pylon|tower|turm/, "tower"],
	[/nose|gearbox|roll|susp|wing|rear|front|car|hood|bumper/, "car"],
];
const ICON_COLOR = { tv: "#4da3ff", drone: "#ff9f1a", heli: "#3ddcd2", blimp: "#3ddcd2", curve: "#b57cff",
	chicane: "#b57cff", straight: "#b57cff", chase: "#ff5c8a", car: "#ff5c8a", cockpit: "#ff5c8a",
	pit: "#ffd23f", mountain: "#8be04e", gyro: "#ff5c8a", flag: "#ffffff", tower: "#9aa0aa" };

/** Symbol for a camera name when the key is set to "auto". */
export function autoIcon(name) {
	const n = String(name || "").toLowerCase();
	for (const [re, id] of AUTO_ICON) if (re.test(n)) return id;
	return "camera";
}

const isColor = (c) => typeof c === "string" && /^#[0-9a-f]{6}$/i.test(c);

/** The look a key's settings ask for: {icon, color, lines}. */
export function keyStyle(settings, name) {
	const s = settings || {};
	const icon = ICONS[s.icon] ? s.icon : autoIcon(name);
	const color = isColor(s.color) ? s.color : (ICON_COLOR[icon] || "#ffffff");
	return { icon, color, lines: splitLabel(String(s.label || "").trim() || name || "") };
}

/** Up to two lines: "|" or a line break split by hand, else at the space nearest the middle. */
export function splitLabel(text) {
	const t = String(text || "").trim();
	if (!t) return [];
	const hand = t.split(/\s*(?:\||\r?\n)\s*/).filter(Boolean);
	if (hand.length > 1) return [hand[0], hand.slice(1).join(" ")];
	if (t.length <= 9 || !t.includes(" ")) return [t];
	let best = -1;
	for (let i = t.indexOf(" "); i >= 0; i = t.indexOf(" ", i + 1)) {
		if (best < 0 || Math.abs(i - t.length / 2) < Math.abs(best - t.length / 2)) best = i;
	}
	return [t.slice(0, best), t.slice(best + 1)];
}

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// bold sans: a character is about 0.6 of the font size wide
function fontFor(lines, max, width = 130) {
	const longest = Math.max(1, ...lines.map((l) => l.length));
	return Math.max(13, Math.min(max, Math.floor(width / (0.56 * longest))));
}

/** Small symbol alone (settings window picker). */
export function iconSvg(id, color = "#d8d8d8") {
	const ic = ICONS[id];
	if (!ic || !ic.svg) return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48"><text x="24" y="31" font-size="18" font-weight="800" text-anchor="middle" fill="${color}" font-family="Segoe UI,Arial,sans-serif">Abc</text></svg>`;
	return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" fill="none" stroke="${color}" color="${color}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">${ic.svg}</svg>`;
}

/**
 * The whole key as SVG.
 * @param {{icon:string,color:string,lines:string[],active?:boolean,missing?:boolean}} k
 */
export function renderKey({ icon, color, lines, active = false, missing = false }) {
	const ic = ICONS[icon] || ICONS.camera;
	const textOnly = !ic.svg;
	const bg = active ? "#0d4a22" : "#141418";
	const frame = active
		? `<rect x="4" y="4" width="${S - 8}" height="${S - 8}" rx="14" fill="none" stroke="#3ddc6a" stroke-width="8"/>`
		: `<rect x="2" y="2" width="${S - 4}" height="${S - 4}" rx="16" fill="none" stroke="${color}" stroke-opacity="0.35" stroke-width="3"/>`;
	const fg = active ? "#ffffff" : color;
	let body = "";
	if (textOnly) {
		const f = fontFor(lines, 38, 130);
		const gap = f * 1.12;
		const y0 = S / 2 - ((lines.length - 1) * gap) / 2 + f * 0.36;
		body = lines.map((l, k) => `<text x="72" y="${(y0 + k * gap).toFixed(1)}" font-size="${f}">${esc(l)}</text>`).join("");
	} else {
		body = `<g transform="translate(44 12) scale(1.1667)" fill="none" stroke="${fg}" color="${fg}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">${ic.svg}</g>`;
		const f = fontFor(lines, 25);
		const ys = lines.length > 1 ? [100, 100 + f * 1.1] : [110];
		body += lines.map((l, k) => `<text x="72" y="${ys[k].toFixed(1)}" font-size="${f}">${esc(l)}</text>`).join("");
	}
	const dim = missing ? ' opacity="0.35"' : "";
	const gone = missing ? '<path d="M24 120L120 24" stroke="#e0574f" stroke-width="7" stroke-linecap="round"/>' : "";
	return `<svg xmlns="http://www.w3.org/2000/svg" width="${S}" height="${S}" viewBox="0 0 ${S} ${S}">`
		+ `<rect width="${S}" height="${S}" rx="18" fill="${bg}"/>${frame}`
		+ `<g${dim} fill="${fg}" font-family="Segoe UI,Arial,sans-serif" font-weight="700" text-anchor="middle">${body}</g>${gone}</svg>`;
}

export const dataUrl = (svg) => "data:image/svg+xml;charset=utf8," + encodeURIComponent(svg);
