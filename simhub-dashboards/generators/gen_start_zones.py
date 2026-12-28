"""CAS Start Zones (CAS Community plugin, CASPlugin.CAS.Zone.*).

  620 x 220 overlay: on the formation lap the zone I am in, the metres to the next one, its
  rules and - in the zones with rules for it - my place and my speed (green = fine, red = wrong,
  yellow = too slow / place lost).  Nothing on screen otherwise.

python3 gen_start_zones.py  -> ../release/CAS Start Zones.simhubdash
"""
import json, os, uuid, zipfile

from gen_race_control import RC, TX, SRC

HERE = os.path.dirname(os.path.abspath(__file__))
NAME, W, H = "CAS Start Zones", 620, 220
P = "CASPlugin.CAS.Zone."
SHOW = f"$prop('CASPlugin.CAS.Active') && $prop('{P}Show')"
WHT, GRN, RED, YEL = "#FFFFFFFF", "#E61F9D55", "#E6D62839", "#E6E0A800"
# black text on the yellow zone, white on the others
ON_ZONE = f"return $prop('{P}Zone')==3?'#FF101218':'{WHT}'"


def state(I, key, label, left, w):
    st, ve = f"$prop('{P}{key}State')", f"return {SHOW} && $prop('{P}{key}State')>0"
    wrong, warn = (2, 3)
    I.append(RC(f"{key}bg", 148, left, w, 60, "#00000000", 8, ve=ve,
                ce=f"var s={st};return s=={wrong}?'{RED}':s=={warn}?'{YEL}':'{GRN}'"))
    col = f"return {st}=={warn}?'#FF101218':'{WHT}'"
    I.append(TX(f"{key}l", 151, left + 12, w - 24, 20, "", 14, WHT, 0, ve=ve, ce=col, te=label))
    it = TX(f"{key}t", 170, left + 12, w - 20, 34, "", 21, WHT, 0, ve=ve, ce=col, te=f"return $prop('{P}{key}Text')")
    # long texts must not be cut off
    it["Bindings"]["FontSize"] = {"Formula": {"Interpreter": 1, "Expression":
                                  f"var n=String($prop('{P}{key}Text')||'').length;return n>34?14:n>27?16:n>22?18:21"},
                                  "Mode": 2, "TargetPropertyName": "FontSize"}
    I.append(it)


def items():
    I, ve = [], f"return {SHOW}"
    I.append(RC("bg", 0, 0, W, H, "#CC101218", 12, ve=ve))
    I.append(RC("badge", 12, 12, 96, 124, "#00000000", 10, ve=ve, ce=f"return $prop('{P}Color')"))
    I.append(TX("zl", 16, 12, 96, 24, "ZONE", 18, WHT, 1, ve=ve, ce=ON_ZONE))
    I.append(TX("z", 36, 12, 96, 94, "", 82, WHT, 1, ve=ve, ce=ON_ZONE, te=f"return $prop('{P}Zone')"))
    I.append(TX("title", 10, 122, 488, 40, "", 30, WHT, 0, ve=ve, te=f"return $prop('{P}Title')"))
    I.append(TX("next", 48, 122, 488, 34, "", 25, "#FFFFC76B", 0, ve=ve, te=f"return $prop('{P}Next')"))
    r = TX("rule", 84, 122, 488, 54, "", 18, "#FFE4E7EB", 0, "Normal", ve=ve, te=f"return $prop('{P}Rule')")
    r["TextWrapping"] = 2
    I.append(r)
    de = f"String($prop('{P}Rule')||'').search(/[äöüß]|ist|der|nicht/)>=0"
    state(I, "Place", f"return {de}?'DEIN PLATZ':'YOUR PLACE'", 12, 296)
    state(I, "Speed", f"return {de}?'DEIN TEMPO':'YOUR SPEED'", 316, 292)
    return I


def main():
    z = zipfile.ZipFile(SRC)
    d = json.loads(z.read('TEST\\TEST.djson').decode())
    m = json.loads(z.read('TEST\\TEST.djson.metadata').decode())
    I = items()
    d.update({"Id": str(uuid.uuid4()), "BaseWidth": W, "BaseHeight": H, "BackgroundColor": "#00000000", "IsOverlay": True})
    d["Metadata"]["IsOverlay"] = True
    d["Screens"][0].update({"ScreenId": str(uuid.uuid4()), "Items": I, "BackgroundColor": "#00000000"})
    m.update({"Title": NAME, "Width": float(W), "Height": float(H), "IsOverlay": True})
    with zipfile.ZipFile(os.path.join(HERE, "..", "release", NAME + ".simhubdash"), "w", zipfile.ZIP_DEFLATED) as zo:
        zo.writestr(f"{NAME}\\{NAME}.djson", json.dumps(d))
        zo.writestr(f"{NAME}\\{NAME}.djson.metadata", json.dumps(m, indent=2))
        zo.writestr(f"{NAME}\\JavascriptExtensions\\sample.js", z.read('TEST\\JavascriptExtensions\\sample.js'))
    print(NAME, W, "x", H, "items:", len(I))


if __name__ == "__main__":
    main()
