"""CAS Pedal Arrow (CAS Community plugin, CASPlugin.CAS.Pedal.*).

  240 x 240 overlay, transparent: ONE arrow for the main screen.
    colour     light .. dark green = a little .. full throttle, white = no throttle,
               light .. deep red = a little .. full brake
    circle     my real pedals in the same colours: right = it melts into the arrow
    direction  up = straight on, turned = the next bend goes there
    bottom     whose lap the arrow follows: OWN (white), TEAM + name (orange), TRACK MAP (grey)
  Nothing on screen in the pits, on the pace lap, under a caution or in a replay.

python3 gen_pedal_arrow.py  -> ../release/CAS Pedal Arrow.simhubdash   (needs pillow)
"""
import base64, io, json, os, uuid, zipfile
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "CAS Pedal Arrow"
P = "CASPlugin.CAS.Pedal."
SHOW = f"return $prop('CASPlugin.CAS.Active') && $prop('{P}Show')"
UPD = "$prop('CASPlugin.CAS.Update.Show')"
TIP = "($prop('CASPlugin.CAS.Engineer.Tip')||'')!=''"      # tip for the corner coming up: bigger, instead of the hint
HINT = f"return $prop('CASPlugin.CAS.Active') && ({UPD} || ($prop('{P}Hint')!='' && !{TIP}))"
# whose lap the arrow follows; Template = the team mate's name, "" = mine
SOURCE = (f"var n=$prop('{P}Template')||'', s=$prop('{P}Source')||''; "
          "if(n!=''){var t=s.substring(n.length), w=n.split(' '); "
          "if(w.length>1) n=w[0].charAt(0)+'. '+w.slice(1).join(' '); "
          "if(n.length>15) n=n.substring(0,14)+'.'; return 'TEAM '+n+t;} "
          "return s.indexOf('own lap')==0 ? 'OWN'+s.substring(7) : s.toUpperCase()")
SOURCE_COL = (f"return ($prop('{P}Template')||'')!='' ? '#FFFF9A3C' : ($prop('{P}Source')||'').indexOf('own lap')==0 ? '#FFFFFFFF' : '#FFB8C0CC'")
SIZE = 240                       # picture and overlay

# arrow pointing up, inside the circle of the picture so that it can turn
SHAPE = [(120, 26), (196, 112), (150, 112), (150, 206), (90, 206), (90, 112), (44, 112)]


def picture(layers):
    """layers: [(outline width, colour)], drawn from back to front, 4x oversampled."""
    k = 4
    im = Image.new("RGBA", (SIZE * k, SIZE * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pts = [(x * k, y * k) for x, y in SHAPE]
    for w, col in layers:
        d.polygon(pts, fill=col)
        if w:
            d.line(pts + [pts[0]], fill=col, width=2 * w * k)
            for x, y in pts:
                d.ellipse((x - w * k, y - w * k, x + w * k, y + w * k), fill=col)
    out = io.BytesIO()
    im.resize((SIZE, SIZE), Image.LANCZOS).save(out, "PNG")
    return out.getvalue()



def circle(x, y, r):
    k = 4
    im = Image.new("RGBA", (SIZE * k, SIZE * k), (128, 128, 128, 0))
    ImageDraw.Draw(im).ellipse(((x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k), fill=(128, 128, 128, 255))
    out = io.BytesIO()
    im.resize((SIZE, SIZE), Image.LANCZOS).save(out, "PNG")
    return out.getvalue()


IMAGES = {
    # rim: dark outside, white inside - every colour is readable on asphalt, grass and sky
    "arrow_rim": picture([(12, (10, 12, 16, 215)), (7, (255, 255, 255, 255))]),
    # grey on purpose: SimHub paints it (fill colour); an old SimHub that cannot shows grey, not "white = lift"
    "arrow": picture([(2, (128, 128, 128, 255))]),
    # my own feet, inside the head of the arrow (turns with it); no edge, so that the same colour disappears
    "arrow_foot": circle(120, 86, 35),
}


def bnd(e, t):
    return {"Formula": {"Interpreter": 1, "Expression": e}, "Mode": 2, "TargetPropertyName": t}


def border():
    return {"BorderColor": "#00000000", "RadiusTopLeft": 0, "RadiusTopRight": 0, "RadiusBottomLeft": 0, "RadiusBottomRight": 0}


def item(kind, name, top, left, w, h, **kw):
    it = {"$type": f"SimHub.Plugins.OutputPlugins.GraphicalDash.Models.{kind}, SimHub.Plugins",
          "BackgroundColor": "#00000000", "BorderStyle": border(), "Height": float(h), "Left": float(left),
          "Top": float(top), "Visible": True, "Width": float(w), "Name": name, "Bindings": {}}
    it.update(kw)
    return it


rim = item("ImageItem", "rim", 0, 0, SIZE, SIZE, Image="arrow_rim", Stretch=1, AutoSize=False)
arrow = item("ImageItem", "arrow", 0, 0, SIZE, SIZE, Image="arrow", Stretch=1, AutoSize=False, UseFillColor=True)
for it in (rim, arrow):
    it["Bindings"] = {"Visible": bnd(SHOW, "Visible"), "Rotation": bnd(f"return $prop('{P}Angle')", "Rotation")}
arrow["Bindings"]["FillColor"] = bnd(f"return $prop('{P}Color')", "FillColor")
foot = item("ImageItem", "foot", 0, 0, SIZE, SIZE, Image="arrow_foot", Stretch=1, AutoSize=False, UseFillColor=True)
foot["Bindings"] = {"Visible": bnd(f"{SHOW} && $prop('{P}Circle')", "Visible"), "Rotation": bnd(f"return $prop('{P}Angle')", "Rotation"),
                    "FillColor": bnd(f"return $prop('{P}FootColor')", "FillColor")}
hint = item("TextItem", "hint", 190, 0, SIZE, 50, IsTextItem=True, Font="Roboto", FontWeight="Bold", FontSize=17.0,
            Text="", TextColor="#FFFFFFFF", HorizontalAlignment=1, VerticalAlignment=1, TextWrapping=2)
hint["BackgroundColor"] = "#99101218"
hint["Bindings"] = {"Visible": bnd(HINT, "Visible"), "Text": bnd(f"return {UPD} ? 'CAS plugin update '+$prop('CASPlugin.CAS.Update.Version')+' - open SimHub' : $prop('{P}Hint')", "Text")}
tip = item("TextItem", "tip", 192, 0, SIZE, 44, IsTextItem=True, Font="Roboto", FontWeight="Bold", FontSize=20.0,
           Text="", TextColor="#FFFFFFFF", HorizontalAlignment=1, VerticalAlignment=1)
tip["BackgroundColor"] = "#CC101218"
tip["Bindings"] = {"Visible": bnd(f"return $prop('CASPlugin.CAS.Active') && !{UPD} && {TIP}", "Visible"), "Text": bnd("return $prop('CASPlugin.CAS.Engineer.Tip')", "Text")}
# under the tail of the arrow; hint and tip lie over it while they show
source = item("TextItem", "source", 219, 0, SIZE, 21, IsTextItem=True, Font="Roboto", FontWeight="Bold", FontSize=14.0,
              Text="", TextColor="#FFFFFFFF", HorizontalAlignment=1, VerticalAlignment=1)
source["BackgroundColor"] = "#99101218"
source["Bindings"] = {"Visible": bnd(f"{SHOW} && !{TIP} && !({HINT[7:]})", "Visible"), "Text": bnd(SOURCE, "Text"),
                      "TextColor": bnd(SOURCE_COL, "TextColor")}
ITEMS = [rim, arrow, foot, source, hint, tip]


def main():
    z = zipfile.ZipFile(os.path.join(HERE, "template.zip"))
    d = json.loads(z.read('TEST\\TEST.djson').decode())
    m = json.loads(z.read('TEST\\TEST.djson.metadata').decode())
    d.update({"Id": str(uuid.uuid4()), "BaseWidth": SIZE, "BaseHeight": SIZE, "BackgroundColor": "#00000000", "IsOverlay": True})
    d["Metadata"]["IsOverlay"] = True
    d["Images"] = [{"Name": n, "Extension": ".png", "Modified": False, "Optimized": False, "Width": SIZE, "Height": SIZE,
                    "Length": len(b), "Data": base64.b64encode(b).decode()} for n, b in IMAGES.items()]
    s = d["Screens"][0]
    s.update({"ScreenId": str(uuid.uuid4()), "Items": ITEMS, "BackgroundColor": "#00000000"})
    m.update({"Title": NAME, "Width": float(SIZE), "Height": float(SIZE), "IsOverlay": True})
    with zipfile.ZipFile(os.path.join(HERE, "..", "release", NAME + ".simhubdash"), "w", zipfile.ZIP_DEFLATED) as zo:
        zo.writestr(f"{NAME}\\{NAME}.djson", json.dumps(d))
        zo.writestr(f"{NAME}\\{NAME}.djson.metadata", json.dumps(m, indent=2))
        zo.writestr(f"{NAME}\\JavascriptExtensions\\sample.js", z.read('TEST\\JavascriptExtensions\\sample.js'))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zr:
            for n, b in IMAGES.items():
                zr.writestr(n + ".png", b)
        zo.writestr(f"{NAME}\\{NAME}.djson.ressources", buf.getvalue())
    print(NAME, SIZE, "x", SIZE, "items:", len(ITEMS))


if __name__ == "__main__":
    main()
