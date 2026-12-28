"""CAS Race Control dashboards (CAS Community plugin, CASPlugin.CAS.*).

  CAS Race Control         900 x 340 overlay, transparent background (SimHub overlay / VR):
                           Race Control line from iCASControl, flag bar, car behind + ahead
                           on track with PRO / AM bar, my open penalty (over the flag bar),
                           championship + CAS Rating if the race ended now, incidents.
  CAS Race Control Screen  800 x 480 for an extra display: the same plus the last 4 lines.

python3 gen_race_control.py  -> ../release/
"""
import os, zipfile, json, uuid, base64, io

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "template.zip")
PP = "CASPlugin.CAS."

z = zipfile.ZipFile(SRC)
base = json.loads(z.read('TEST\\TEST.djson').decode())
meta = json.loads(z.read('TEST\\TEST.djson.metadata').decode())
js = z.read('TEST\\JavascriptExtensions\\sample.js')


def BS(r=0, bc="#00000000", bt=0):
    s = {"BorderColor": bc, "RadiusTopLeft": r, "RadiusTopRight": r, "RadiusBottomLeft": r, "RadiusBottomRight": r}
    if bt > 0:
        s.update({"BorderTop": bt, "BorderBottom": bt, "BorderLeft": bt, "BorderRight": bt})
    return s


def bnd(e, t):
    return {"Formula": {"Interpreter": 1, "Expression": e}, "Mode": 2, "TargetPropertyName": t}


def TX(name, top, left, w, h, static="", size=26, color="#FFFFFFFF", align=0, weight="Bold", te=None, ce=None, ve=None):
    it = {"$type": "SimHub.Plugins.OutputPlugins.GraphicalDash.Models.TextItem, SimHub.Plugins", "IsTextItem": True,
          "Font": "Roboto", "FontWeight": weight, "FontSize": float(size), "Text": static, "TextColor": color,
          "HorizontalAlignment": align, "VerticalAlignment": 1, "BackgroundColor": "#00000000", "BorderStyle": BS(),
          "Height": float(h), "Left": float(left), "Top": float(top), "Visible": True, "Width": float(w),
          "Name": name, "Bindings": {}}
    if te: it["Bindings"]["Text"] = bnd(te, "Text")
    if ce: it["Bindings"]["TextColor"] = bnd(ce, "TextColor")
    if ve: it["Bindings"]["Visible"] = bnd(ve, "Visible")
    return it


def RC(name, top, left, w, h, color, r=0, bc="#00000000", bt=0, ce=None, ve=None, be=None):
    it = {"$type": "SimHub.Plugins.OutputPlugins.GraphicalDash.Models.RectangleItem, SimHub.Plugins",
          "IsRectangleItem": True, "BackgroundColor": color, "BorderStyle": BS(r, bc, bt), "Height": float(h),
          "Left": float(left), "Top": float(top), "Visible": True, "Width": float(w), "Name": name, "Bindings": {}}
    if ce: it["Bindings"]["BackgroundColor"] = bnd(ce, "BackgroundColor")
    if ve: it["Bindings"]["Visible"] = bnd(ve, "Visible")
    if be: it["Bindings"]["BorderColor"] = bnd(be, "BorderColor")
    return it


def IM(name, top, left, w, h, image, ve=None):
    """A picture from the dashboard's own images (LOGOS below), kept in proportion."""
    it = {"$type": "SimHub.Plugins.OutputPlugins.GraphicalDash.Models.ImageItem, SimHub.Plugins",
          "Image": image, "Stretch": 1, "AutoSize": False, "BackgroundColor": "#00000000", "BorderStyle": BS(),
          "Height": float(h), "Left": float(left), "Top": float(top), "Visible": True, "Width": float(w),
          "Name": name, "Bindings": {}}
    if ve: it["Bindings"]["Visible"] = bnd(ve, "Visible")
    return it


# logos shipped inside the dashboards (SimHub keeps a dashboard's pictures in "Images")
LOGOS = {"cas": "cas-community.png", "cls": "cls-logo.png"}


def images_json():
    from PIL import Image
    out = []
    for name, f in LOGOS.items():
        data = open(os.path.join(HERE, "assets", f), "rb").read()
        w, h = Image.open(io.BytesIO(data)).size
        out.append({"Name": name, "Extension": ".png", "Modified": False, "Optimized": False,
                    "Width": w, "Height": h, "Length": len(data), "Data": base64.b64encode(data).decode()})
    return out


PANEL = "#E6101218";
# overlay background alpha (Andreas 21.12.: the overlay is a black box that hid iRacing's
# chequered flag -> 75 %); text stays solid. None = the colour as the plugin sends it.
BG_ALPHA = None


def bgprop(prop):
    """Background colour binding of a plugin colour property, with BG_ALPHA applied."""
    if not BG_ALPHA:
        return f"return $prop('{prop}')"
    return (f"var c=String($prop('{prop}')||'');"
            f"return (c.length==9&&c.substr(1,2)!='00')?'#{BG_ALPHA}'+c.substr(3):c")


def panel():
    return "#" + BG_ALPHA + PANEL[3:] if BG_ALPHA else PANEL


BORD = "#FF2A313A"; LBL = "#FF8B949E"; WHT = "#FFFFFFFF"; GRY = "#FFCFD3D8"
AMB = "#FFFFB020"; GRN = "#FF39D98A"; RED = "#FFFF5D5D"

# dark text on the light banner colours (yellow caution, white flags)
def dark_on(colprop):
    return (f"var c=String($prop('{colprop}')||'').toUpperCase();"
            f"return (c=='#FFFDD835'||c=='#FFFFFFFF'||c=='#FFFFA000')?'#FF000000':'#FFFFFFFF'")


def rc_banner(I, top, left, w, h):
    show = f"return $prop('{PP}RC.Show')"
    I.append(RC("rcbg", top, left, w, h, "#00000000", 8, ve=show, ce=bgprop(PP + "RC.Color")))
    I.append(RC("rcme", top, left, 10, h, AMB, 0, ve=f"return $prop('{PP}RC.Show') && $prop('{PP}RC.ForMe')"))
    I.append(TX("rchead", top + 4, left + 20, w - 40, 26, "", 18, WHT, 0, ve=show,
                te=f"return $prop('{PP}RC.Header')", ce=dark_on(PP + "RC.Color")))
    I.append(TX("rctext", top + 28, left + 20, w - 40, h - 32, "", 30, WHT, 0, ve=show,
                te=f"return $prop('{PP}RC.Text')", ce=dark_on(PP + "RC.Color")))


def flag_bar(I, top, left, w, h):
    show = f"return $prop('{PP}Flag.Show')"
    I.append(RC("flbg", top, left, w, h, "#00000000", 6, bc="#FF404040", bt=1, ve=show,
                ce=bgprop(PP + "Flag.Color")))
    I.append(TX("fltext", top, left, w, h, "", 24, WHT, 1, ve=show,
                te=f"return $prop('{PP}Flag.Text')", ce=dark_on(PP + "Flag.Color")))


def rival(I, key, label, top, left, w, h, small=False):
    b = f"{PP}{key}."
    ns, gs, nx = (19, 22, 138) if small else (24, 26, 158)
    valid = f"return $prop('{b}Valid')"
    I.append(RC(f"{key}bg", top, left, w, h, panel(), 8, BORD, 1, be=(
        f"if(!$prop('{b}Valid'))return '{BORD}';if($prop('{b}Lapping'))return '#FF1E88E5';"
        f"if($prop('{b}Faster'))return '#FF7E57C2';return '{BORD}'")))
    I.append(TX(f"{key}lbl", top + 4, left + 14, 120, 22, label, 15, LBL, 0))
    I.append(TX(f"{key}tag", top + 4, left + 120, w - 134, 22, "", 15, AMB, 2, ve=valid, te=(
        f"if($prop('{b}InPit'))return 'IN PIT';if($prop('{b}Lapping'))return 'LAPPING YOU';"
        f"if($prop('{b}Faster'))return 'FASTER CLASS';if($prop('{b}Lapped'))return 'LAPPED';return ''")))
    # class colour strip, PRO / AM bar
    I.append(RC(f"{key}cls", top + 30, left + 10, 6, h - 40, "#00000000", 0, ve=valid,
                ce=f"return $prop('{b}ClassColor')"))
    I.append(RC(f"{key}pa", top + 34, left + 22, 10, h - 48, "#00000000", 2, bc="#00000000", bt=1,
                ve=f"return $prop('{b}Valid') && $prop('{b}ProAm')!=''",
                ce=f"return $prop('{b}ProAmColor')",
                be=f"return $prop('{b}ProAm')=='NR'?'#FFFFFFFF':'#00000000'"))
    I.append(TX(f"{key}pat", top + 30, left + 38, 54, h - 40, "", 20, WHT, 0, ve=valid,
                te=f"return $prop('{b}ProAm')", ce=(
                    f"var p=$prop('{b}ProAm');return p=='PRO'?'{RED}':(p=='AM'?'{GRN}':'{LBL}')")))
    I.append(TX(f"{key}num", top + 30, left + 88, 56, h - 40, "", 20 if small else 22, GRY, 0, ve=valid,
                te=f"var n=$prop('{b}Number');return n?'#'+n:''"))
    I.append(TX(f"{key}name", top + 30, left + nx, w - nx - 100, h - 40, "", ns, WHT, 0, ve=valid,
                te=f"return $prop('{b}Name')"))
    I.append(TX(f"{key}gap", top + 30, left + w - 100, 88, h - 40, "", gs, WHT, 2, ve=valid,
                te=f"var g=$prop('{b}GapText');return g?g+'s':''"))
    I.append(TX(f"{key}none", top + 30, left + 22, w - 40, h - 40, "-", 22, LBL, 0,
                ve=f"return !$prop('{b}Valid')"))


def penalty_box(I, top, left, w, h, size=24):
    """My open penalty - lies over the flag bar until it is served."""
    show = f"return $prop('{PP}Pen.Show')"
    I.append(RC("penbg", top, left, w, h, "#00000000", 6, bc="#FFFFFFFF", bt=2, ve=show,
                ce=bgprop(PP + "Pen.Color")))
    I.append(TX("pentext", top, left + 16, w * 0.5, h, "", size, WHT, 0, ve=show,
                te=f"return $prop('{PP}Pen.Text')", ce=dark_on(PP + "Pen.Color")))
    I.append(TX("pensub", top, left + w * 0.5, w * 0.5 - 16, h, "", size - 8, WHT, 2, "Normal", ve=show,
                te=f"return $prop('{PP}Pen.Sub')", ce=dark_on(PP + "Pen.Color")))


def champ_cr(I, top, left, w, h, size=20):
    """Championship if the race ended now (left) and the CAS Rating estimate (right)."""
    half = (w - 8) // 2
    ch = f"return $prop('{PP}Champ.Show')"
    I.append(RC("chbg", top, left, half, h, panel(), 8, BORD, 1, ve=ch))
    I.append(TX("chtext", top + 4, left + 12, half - 24, h // 2, "", size, WHT, 0, ve=ch,
                te=f"return $prop('{PP}Champ.Text')", ce=f"return $prop('{PP}Champ.MoveColor')"))
    I.append(TX("chline2", top + h // 2, left + 12, half - 24, h // 2 - 4, "", size - 5, LBL, 0, "Normal", ve=ch,
                te=f"return $prop('{PP}Champ.Line2')"))
    cr = f"return $prop('{PP}CR.Show')"
    x = left + half + 8
    I.append(RC("crbg", top, x, half, h, panel(), 8, "#FFFF6B35", 1, ve=cr))
    I.append(TX("crtext", top + 4, x + 12, half - 24, h // 2, "", size, WHT, 0, ve=cr,
                te=f"return $prop('{PP}CR.Text')", ce=f"return $prop('{PP}CR.Color')"))
    I.append(TX("crinc", top + h // 2, x + 12, half - 24, h // 2 - 4, "", size - 5, AMB, 0, "Normal", ve=cr,
                te=f"return $prop('{PP}CR.IncText')"))


def inc_line(I, top, left, w, h, size=22):
    I.append(TX("inc", top, left, w, h, "", size, GRY, 0, te=f"return 'INC  '+$prop('{PP}Inc.Text')", ce=(
        f"var t=$prop('{PP}Inc.ToNextPenalty');var n=$prop('{PP}Inc.NextPenaltyAt');"
        f"if(n<=0)return '{GRY}';return t<=2?'{RED}':(t<=4?'{AMB}':'{GRY}')")))


def status_line(I, top, left, w, h):
    I.append(TX("rcst", top, left, w, h, "", 14, LBL, 2, te=(
        f"if($prop('{PP}Update.Show'))return 'CAS PLUGIN UPDATE '+$prop('{PP}Update.Version')+' · open SimHub';"
        f"if(!$prop('{PP}Active'))return 'CAS · no iRacing data - game in SimHub = iRacing?';"
        f"return 'RACE CONTROL · '+($prop('{PP}RC.Connected')?'connected':$prop('{PP}RC.Status'))"),
        ce=f"return $prop('{PP}Update.Show')?'{AMB}':$prop('{PP}RC.Connected')?'{GRN}':'{LBL}'"))


def write(name, W, H, items, bg, overlay=False):
    d = json.loads(json.dumps(base)); d["Id"] = str(uuid.uuid4()); d["BaseWidth"] = W; d["BaseHeight"] = H
    d["Images"] = images_json()
    d["BackgroundColor"] = bg; d["IsOverlay"] = overlay; d["Metadata"]["IsOverlay"] = overlay; d["Screens"][0]["ScreenId"] = str(uuid.uuid4()); d["Screens"][0]["Items"] = items
    d["Screens"][0]["BackgroundColor"] = bg   # the template screen is solid black - an overlay must be see-through
    m = json.loads(json.dumps(meta)); m["Title"] = name; m["Width"] = float(W); m["Height"] = float(H)
    m["IsOverlay"] = overlay   # listed under "Overlays" -> can go into an auto-start overlay layout
    out = os.path.join(HERE, "..", "release", f"{name}.simhubdash")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        zo.writestr(f"{name}\\{name}.djson", json.dumps(d))
        zo.writestr(f"{name}\\{name}.djson.metadata", json.dumps(m, indent=2))
        zo.writestr(f"{name}\\JavascriptExtensions\\sample.js", js)
        # the same pictures the way SimHub saves them itself (zip next to the .djson)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zr:
            for n, f in LOGOS.items():
                zr.write(os.path.join(HERE, "assets", f), n + ".png")
        zo.writestr(f"{name}\\{name}.djson.ressources", buf.getvalue())
    print(name, W, "x", H, "items:", len(items))


# ---- overlay: transparent, only what matters ------------------------------------
BG_ALPHA = "BF"   # 75 % - the game shows through
W, H = 900, 340
I = []
rc_banner(I, 0, 0, W, 86)
flag_bar(I, 94, 0, W, 40)
penalty_box(I, 94, 0, W, 40)
rival(I, "Ahead", "AHEAD", 142, 0, W // 2 - 4, 92)
rival(I, "Behind", "BEHIND", 142, W // 2 + 4, W // 2 - 4, 92)
champ_cr(I, 242, 0, W, 54)
I.append(RC("incbg", 302, 0, W, 36, panel(), 6, BORD, 1))
I.append(IM("logocas", 303, 8, 112, 34, "cas"))
inc_line(I, 302, 132, 360, 36, 20)
status_line(I, 302, 480, 296, 36)
I.append(IM("logocls", 304, 786, 106, 32, "cls"))
if __name__ == "__main__":
    write("CAS Race Control", W, H, I, "#00000000", overlay=True)

# ---- extra screen: everything + the last 5 lines ----------------------------------
BG_ALPHA = None   # own screen, no game behind it
W, H = 800, 480
I = [RC("bg", 0, 0, W, H, "#FF000000")]
rc_banner(I, 6, 6, W - 12, 86)
I.append(TX("rcidle", 6, 20, W - 40, 86, "RACE CONTROL", 22, "#FF3A4048", 1,
            ve=f"return !$prop('{PP}RC.Show')"))
I.append(IM("logocas", 14, 16, 238, 70, "cas", ve=f"return !$prop('{PP}RC.Show')"))
I.append(IM("logocls", 16, W - 16 - 196, 196, 66, "cls", ve=f"return !$prop('{PP}RC.Show')"))
flag_bar(I, 98, 6, W - 12, 38)
penalty_box(I, 98, 6, W - 12, 38, 22)
rival(I, "Ahead", "AHEAD", 142, 6, W // 2 - 9, 86, small=True)
rival(I, "Behind", "BEHIND", 142, W // 2 + 3, W // 2 - 9, 86, small=True)
inc_line(I, 232, 14, 400, 32, 20)
status_line(I, 232, 400, W - 414, 32)
champ_cr(I, 268, 6, W - 12, 50, 18)
I.append(RC("logbg", 324, 6, W - 12, H - 330, PANEL, 8, BORD, 1))
for n in range(1, 5):
    b = f"{PP}RC.Line{n}."
    y = 326 + (n - 1) * 37
    has = f"return $prop('{b}Text')!=''"
    I.append(RC(f"l{n}c", y + 5, 16, 6, 27, "#00000000", 0, ve=has, ce=f"return $prop('{b}Color')"))
    I.append(TX(f"l{n}t", y, 30, 70, 37, "", 16, LBL, 0, ve=has, te=f"return $prop('{b}Time')"))
    I.append(TX(f"l{n}x", y, 100, W - 120, 37, "", 19, WHT, 0, ve=has,
                te=f"var h=$prop('{b}Header');var t=$prop('{b}Text');return (h&&h!='RACE CONTROL'?h+': ':'')+t",
                ce=f"return $prop('{b}ForMe')?'{AMB}':'{WHT}'"))
if __name__ == "__main__":
    write("CAS Race Control Screen", W, H, I, "#FF000000")
