// "Kamera-Platz" keys: a key holds a PLACE (1, 2, 3 ...) instead of a camera
// name and shows whatever camera iRacing lists at that place on the loaded
// track (Thomas, 15.12.2026: the scene switcher opens the iRacing page of the
// XL decks - that page should show the cameras of every track by itself).
// "Weitere Kameras" pages all place keys at once when a track has more
// cameras than keys. Pure functions.

/** The group at this place, or null. place is 1-based, offset 0-based. */
export function slotGroup(groups, place, offset = 0) {
	const i = offset + place - 1;
	return Number.isInteger(i) && i >= 0 && i < (groups?.length || 0) ? groups[i] : null;
}

/** Offset after a "Weitere Kameras" press: one page further, after the last back to the start. */
export function nextOffset(offset, pageSize, count) {
	if (!(pageSize > 0) || count <= pageSize) return 0;
	const n = offset + pageSize;
	return n < count ? n : 0;
}

/** Text lines for the "Weitere Kameras" key. */
export function moreLines(offset, pageSize, count, connected) {
	if (!connected) return ["Weitere", "Kameras"];
	if (!count) return ["Keine", "Kameras"];
	if (!(pageSize > 0) || count <= pageSize) return ["Alle", `${count} Kameras`];
	const to = Math.min(count, offset + pageSize);
	return [`${offset + 1}–${to} / ${count}`, "weiter ▸"];
}

/** Place a key stands for: its setting, else its position on the deck (row by row). */
export function placeOf(settings, coordinates, columns) {
	const s = Math.floor(Number(settings?.slot));
	if (s >= 1) return s;
	if (coordinates && columns > 0) return coordinates.row * columns + coordinates.column + 1;
	return 1;
}
