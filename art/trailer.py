"""QCAM • Six millimetres. Edit real Godot captures at 24 fps, without a soundtrack."""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import subprocess
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter


FPS = 24
# Exposures, then output frames. The plate slot and the separate reference files
# are different studies. Do not substitute the clamp sample's 42.8% here.
COUNTS = dict(home=1, plain=1, project=114, picked=42, faces=1, new=48, part=56, measure=1, distance=1, library=1,
              dimensions=48, box=60, impact=100, stop=56, tool23=36, tool27=36,
              reach=88, finish=120, result=1, drawing=50, mesh=55, signature=90)
def read(folder):
    groups = defaultdict(list)
    for line in (folder/"poses.txt").read_text().splitlines():
        row = json.loads(line)
        groups[row["shot"]].append(row)
    if {k:len(v) for k,v in groups.items()} != COUNTS:
        raise ValueError("Capture incomplete")
    for shot in ["impact","stop","tool23"]:
        if not groups[shot][-1]["contact"]:
            raise ValueError("Missing modeled contact")
    if any(r["contact"] for s in ["tool27","reach","finish","result"] for r in groups[s]):
        raise ValueError("Unexpected contact on T27")
    return groups



# Duration in frames. Camera keyframes track the window and its live controls.
# Cursor coordinates are in a 500 x 298 composition grid, not input events.
CUT = [
    ("home",60),("project",132),("picked",72),("faces",60),
    ("measure",36),("distance",60),("library",48),("dimensions",72),
    ("box",72),("stop",60),("tool23",54),("tool27",54),("finish",108),
    ("drawing",42),("mesh",54),("return",72),
]
SHORT = [
    ("home",36),("project",77),("picked",40),("dimensions",35),
    ("box",36),("tool23",36),("tool27",32),("finish",48),("return",20),
]

# Scale 1 fits the frame. A larger scale focuses a control, never a text card.
CAMERA = {
    "home":[(0,.86,.5,.5),(.72,1.05,.33,.8),(1,1.05,.33,.8)],
    "project":[(0,.92,.5,.5),(.26,.92,.5,.5),(.58,.99,.52,.5),(1,.99,.5,.55)],
    "picked":[(0,.99,.5,.55),(.55,1.17,.055,.65),(.88,.99,0,.22)],
    "faces":[(0,.96,.5,.5),(.55,1.15,1,0),(1,.96,.5,.5)],
    "measure":[(0,.96,.5,.5),(1,1.20,.09,.45)],
    "distance":[(0,1.20,.09,.45),(.44,1.24,.09,.45),(1,.96,.5,.5)],
    "library":[(0,.96,.5,.5),(.51,1.11,0,0),(1,.96,.5,.5)],
    "dimensions":[(0,.96,.5,.5),(.6,1.07,.98,.75),(1,1.07,.98,.96)],
    "box":[(0,1.07,.98,.96),(.36,.97,.5,.5),(.93,1.12,1,1)],
    "stop":[(0,.97,.5,.5),(.7,1.08,1,0)],
    "tool23":[(0,.97,.5,.5),(.72,1.12,1,.41)],
    "tool27":[(0,1.12,1,.41),(.77,.97,.5,.5)],
    "finish":[(0,.97,.5,.5),(.48,1.02,.5,.95),(1,.96,.5,.5)],
    "return":[(0,.96,.5,.5),(1,.88,.5,.5)],
}
POINTER = {
    "home":[(.02,346,147),(.32,322,160),(.85,172,229)],
    "project":[(0,172,229),(.21,81,10),(.4,35,42),(.61,282,106),(.95,232,169)],
    "picked":[(0,232,169),(.47,248,176),(.88,39,67)],
    "faces":[(0,39,67),(.48,401,93),(.93,31,54)],
    "measure":[(0,31,54),(.38,112,136),(.93,246,136)],
    "distance":[(0,246,136),(.48,198,132),(.91,446,9)],
    "library":[(0,103,59),(.34,74,76),(.88,439,10)],
    "dimensions":[(0,439,10),(.33,430,99),(.91,425,262)],
    "box":[(0,425,262),(.48,413,242),(.90,436,262)],
    "tool23":[(0,409,104),(.84,408,134)],
    "tool27":[(0,408,134),(.45,435,96),(.93,64,266)],
    "finish":[(0,64,266),(.22,114,265),(.82,151,264)],
}
TAPS = {"home","project","picked","faces","measure","distance","library","dimensions","box","tool23","tool27"}


def ease(x):
    t = min(1,max(0,x))
    return t*t*t*(10+t*(6*t-15))


def animate(keys,t):
    for a,b in zip(keys,keys[1:]):
        if t <= b[0]:
            u = ease((t-a[0])/(b[0]-a[0]))
            return tuple(x+(y-x)*u for x,y in zip(a[1:],b[1:]))
    return keys[-1][1:]


@lru_cache(None)
def pointer(pressed):
    im=Image.new("RGBA",(240,300))
    draw=ImageDraw.Draw(im)
    points=[(16,16),(16,226),(68,174),(107,267),(148,249),(108,158),(188,158)]
    draw.polygon(points,"#111215")
    draw.line(points+[points[0]],"white",10,joint="curve")
    size=34 if pressed else 40
    return im.resize((size,round(size*1.25)),Image.Resampling.LANCZOS)


@lru_cache(None)
def backdrop():
    panel=Image.new("RGB",(1,1080))
    panel.putdata([(40-int(22*y/1080),43-int(23*y/1080),48-int(25*y/1080)) for y in range(1080)])
    panel=panel.resize((1920,1080))
    mask=Image.new("L",panel.size)
    ImageDraw.Draw(mask).rounded_rectangle((102,110,1818,1036),42,156)
    panel.paste("black",(0,0,1920,1080),mask.filter(ImageFilter.GaussianBlur(55)))
    return panel


@lru_cache(None)
def corner():
    mask=Image.new("L",(216,216),0)
    ImageDraw.Draw(mask).ellipse((0,0,215,215),255)
    return mask.resize((54,54),Image.Resampling.LANCZOS)


def compose(folder,groups,name,t,short=False):
    rows=groups["project" if name=="return" else name]
    index=round((.64-.46*ease(t) if name=="return" else t)*(len(rows)-1))
    row=rows[index]
    with Image.open(folder/row["file"]) as raw:
        if raw.size!=(row["width"],row["height"]) or raw.width!=1920:
            raise ValueError("Expected a window capture")
        src=raw.convert("RGB")
    # Godot records the content surface only. Restore the Mac frame outside it.
    system_bar = name in ("home","library","drawing","mesh")
    if system_bar:
        canvas=Image.new("RGB",(1920,1144),"#f3f3f5")
        canvas.paste(src,(0,64))
        src=canvas
    controls=ImageDraw.Draw(src)
    for i,color in enumerate(("#ff5f57","#ffbd2e","#28c840")):
        x=24+i*27
        controls.ellipse((x-10,22,x+10,42),fill=color)
    z,ax,ay=animate(CAMERA.get(name,[(0,.96,.5,.5)]),t)
    if name=="home":
        z-=.03*(1-ease(t*3))
    h=round(1080*z)
    w=round(h*src.width/src.height)
    x=round((1920-w)*(ax if w>1920 else .5))
    y=round((1080-h)*(ay if h>1080 else .5))
    frame=src.resize((w,h),Image.Resampling.BICUBIC)
    mask=Image.new("L",(w,h),255)
    c=corner()
    for i,j in ((0,0),(1,0),(0,1),(1,1)):
        mask.paste(c.crop((27*i,27*j,27*i+27,27*j+27)),((w-27)*i,(h-27)*j))
    out=backdrop().copy()
    out.paste(frame,(x,y),mask)
    if name in POINTER:
        keys=POINTER[name]
        if short and name=="picked":
            keys=[(0,232,169),(.54,233,177),(.92,136,203)]
        px,py=animate(keys,t)
        down=name in TAPS and t>.945
        cursor=pointer(down)
        px=x+round(w*px/500)
        py=y+round(h*((64+1080*py/298)/1144 if system_bar else py/298))
        out.paste(cursor,(px-2,py-2),cursor)
    return out


def render(folder,out,short):
    shots=SHORT if short else CUT
    groups=read(folder)
    if sum(n for _,n in shots)!=FPS*(15 if short else 44):
        raise ValueError("Unexpected duration")
    cmd=[os.environ.get("FFMPEG","ffmpeg"),"-v","error","-y","-f","rawvideo",
         "-pix_fmt","rgb24","-s","1920x1080","-r",str(FPS),"-i","pipe:0",
         "-an","-c:v","libx264","-threads","4","-preset","fast","-crf","16",
         "-pix_fmt","yuv420p","-movflags","+faststart","-metadata","title=QCAM desktop",
         "-metadata","comment=QCAM simulation. Edited pointer and window framing. OpenPocket shell by TanskiSzymon, CERN-OHL-P-2.0. https://github.com/TanskiSzymon/open-pocket",str(out)]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as proc:
        for name,length in shots:
            print(name,flush=True)
            for i in range(length):
                proc.stdin.write(compose(folder,groups,name,i/(length-1),short).tobytes())
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Encoder failed")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("frames",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--short",action="store_true")
    a=p.parse_args()
    render(a.frames,a.output,a.short)
