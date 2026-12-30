"""CAS Live Delta (CAS Community plugin, CASPlugin.CAS.Delta.*).

  360 x 112 overlay: time lost (red, bar to the left) or gained (green, bar to the right) in this lap
  against the lap the pedal arrow follows (a team mate's or my own best); small arrow = right now I am
  gaining (up, green) / losing (down, red). Below: the reference, after the line the finished lap.

python3 gen_live_delta.py  -> ../release/CAS Live Delta.simhubdash   (needs pillow)
"""
import base64, io, json, os, uuid, zipfile
from PIL import Image, ImageDraw
from gen_race_control import RC, TX, IM

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "CAS Live Delta"
W, H, N = 360, 112, 15                    # N = parts of the bar on each side
P = "CASPlugin.CAS.Delta."
SHOW = f"$prop('CASPlugin.CAS.Active') && $prop('{P}Show')"
GREEN, RED, GREY = "#FF3ECF74", "#FFFF4D4D", "#FF2B313B"


def triangle(up, rgb):
    k = 4
    im = Image.new("RGBA", (32 * k, 32 * k), (0, 0, 0, 0))
    pts = [(16, 5), (29, 27), (3, 27)] if up else [(16, 27), (29, 5), (3, 5)]
    ImageDraw.Draw(im).polygon([(x * k, y * k) for x, y in pts], fill=rgb + (255,))
    out = io.BytesIO()
    im.resize((32, 32), Image.LANCZOS).save(out, "PNG")
    return out.getvalue()


IMAGES = {"up": triangle(True, (0x3E, 0xCF, 0x74)), "down": triangle(False, (0xFF, 0x4D, 0x4D))}


def items():
    ve = "return " + SHOW
    I = [RC("bg", 0, 0, W, H, "#CC101218", 12, ve=ve),
         TX("value", 6, 60, 240, 54, "", 44, "#FFFFFFFF", 1, ve=ve, te=f"return $prop('{P}Text')", ce=f"return $prop('{P}Color')"),
         IM("gaining", 19, 296, 30, 30, "up", ve=f"return {SHOW} && $prop('{P}Trend')==1"),
         IM("losing", 19, 296, 30, 30, "down", ve=f"return {SHOW} && $prop('{P}Trend')==-1")]
    w, gap, mid = 10, 1, W / 2
    for i in range(N):
        lim = (i + 0.5) / N
        for side, col in ((-1, RED), (1, GREEN)):        # behind = left, ahead = right, like iRacing's own bar
            x = mid + 2 + i * (w + gap) if side > 0 else mid - 2 - w - i * (w + gap)
            on = f"$prop('{P}Bar')>={lim:.4f}" if side < 0 else f"$prop('{P}Bar')<=-{lim:.4f}"
            I.append(RC(f"b{'l' if side < 0 else 'r'}{i}", 64, x, w, 14, GREY, 2, ve=ve, ce=f"return {on} ? '{col}' : '{GREY}'"))
    I.append(RC("mid", 60, mid - 1, 2, 22, "#FFFFFFFF", 0, ve=ve))
    I.append(TX("ref", 84, 6, W - 12, 22, "", 16, "#FFC9D0DA", 1, ve=ve, te=f"return $prop('{P}Ref')"))
    return I


def main():
    z = zipfile.ZipFile(os.path.join(HERE, "template.zip"))
    d = json.loads(z.read('TEST\\TEST.djson').decode())
    m = json.loads(z.read('TEST\\TEST.djson.metadata').decode())
    I = items()
    d.update({"Id": str(uuid.uuid4()), "BaseWidth": W, "BaseHeight": H, "BackgroundColor": "#00000000", "IsOverlay": True})
    d["Metadata"]["IsOverlay"] = True
    d["Images"] = [{"Name": n, "Extension": ".png", "Modified": False, "Optimized": False, "Width": 32, "Height": 32,
                    "Length": len(b), "Data": base64.b64encode(b).decode()} for n, b in IMAGES.items()]
    d["Screens"][0].update({"ScreenId": str(uuid.uuid4()), "Items": I, "BackgroundColor": "#00000000"})
    m.update({"Title": NAME, "Width": float(W), "Height": float(H), "IsOverlay": True})
    with zipfile.ZipFile(os.path.join(HERE, "..", "release", NAME + ".simhubdash"), "w", zipfile.ZIP_DEFLATED) as zo:
        zo.writestr(f"{NAME}\\{NAME}.djson", json.dumps(d))
        zo.writestr(f"{NAME}\\{NAME}.djson.metadata", json.dumps(m, indent=2))
        zo.writestr(f"{NAME}\\JavascriptExtensions\\sample.js", z.read('TEST\\JavascriptExtensions\\sample.js'))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zr:
            for n, b in IMAGES.items():
                zr.writestr(n + ".png", b)
        zo.writestr(f"{NAME}\\{NAME}.djson.ressources", buf.getvalue())
    print(NAME, W, "x", H, "items:", len(I))


if __name__ == "__main__":
    main()
