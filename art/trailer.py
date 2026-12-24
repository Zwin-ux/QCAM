"""QCAM • Six millimetres. Edit real Godot captures at 24 fps, without a soundtrack."""
import argparse
from collections import defaultdict
from functools import lru_cache
import json
import os
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

FPS = 24
INK, PAPER = "#121418", "#f3f3f5"
# Exposures, then output frames. The plate slot and the separate reference files
# are different studies. Do not substitute the clamp sample's 42.8% here.
COUNTS = dict(home=1, new=48, part=56, measure=1, distance=1, library=1,
              dimensions=48, box=60, impact=100, stop=56, tool23=36, tool27=36,
              reach=88, finish=120, result=1, drawing=50, mesh=55, signature=90)
CUT = [
    ("impact", 96), ("part", 60), ("distance", 60), ("library", 54),
    ("dimensions", 54), ("box", 60), ("stop", 54), ("tool23", 48),
    ("tool27", 48), ("reach", 90), ("finish", 120), ("result", 48),
    ("drawing", 48), ("mesh", 54), ("new", 66), ("signature", 96),
]
SHORT = [
    ("impact", 88), ("part", 42), ("tool23", 43), ("tool27", 43),
    ("reach", 80), ("signature", 64),
]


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


def ease(t):
    t = max(0,min(1,t))
    return t*t*(3-2*t)


@lru_cache(None)
def font(size, weight):
    return ImageFont.truetype("/System/Library/Fonts/HelveticaNeue.ttc",size,index=weight)


def type_on(im, x, y, text, size, fill=INK, alpha=1, weight=10, anchor="lm"):
    if alpha > 0:
        ImageDraw.Draw(im,"RGBA").text((x,y), text, anchor=anchor, font=font(size,weight),
                                       fill=fill+f"{int(alpha*255):02x}")


@lru_cache(None)
def card():
    board = Image.new("RGB",(1920,1080),"#f5f6f7")
    mask = Image.new("L",board.size)
    ImageDraw.Draw(mask).rounded_rectangle((96,53,1824,1037),radius=22,fill=53)
    board.paste("#444951",(0,0,*board.size),mask.filter(ImageFilter.GaussianBlur(25)))
    return board


@lru_cache(None)
def clip(size):
    mask = Image.new("L",size)
    ImageDraw.Draw(mask).rounded_rectangle((0,0,size[0]-1,size[1]-1),radius=19,fill=255)
    return mask


def logo(im, mark, x, y, size, t=1):
    icon = mark.resize((size,size), Image.Resampling.LANCZOS)
    if t<1:
        icon = icon.rotate(120*(1-t),Image.Resampling.BICUBIC)
    im.paste(icon,(x,y),icon)


def frame(folder, groups, mark, shot, i, square):
    name, length = shot
    t = i/(length-1)
    u = ease(t)
    src = groups["measure" if name=="distance" and i<14 else name]
    row = src[round(t*(len(src)-1))]
    with Image.open(folder/row["file"]) as f:
        im = f.convert("RGB")
    w = 1080 if square else 1920
    if name in ("impact","reach"):
        k = max(w/im.width,1080/im.height)
        top = (im.height-1080/k)*(.3 if name=="impact" else .51)
        x = (im.width-w/k)*(.64 if name=="impact" else .48)
        return im.resize((w,1080),Image.Resampling.BICUBIC,box=(x,top,x+w/k,top+1080/k))
    if name=="signature":
        board = Image.new("RGB",(w,1080),PAPER)
        a = ease((i+1)/23)
        if square:
            im = ImageOps.fit(im,(1080,745),method=Image.Resampling.BICUBIC)
            board.paste(im,(0,0))
            y,x = 796,292
        else:
            im.thumbnail((1500,930),Image.Resampling.LANCZOS)
            board.paste(im,(round(330+300*a),int((1080-im.height)/2)))
            x,y = 148,480
        logo(board,mark,x,y,119,a)
        type_on(board,x+137,y+56,"QCAM",103,INK,a,1)
        return board
    if square:
        cx = .24 if name=="part" else (.47 if name=="tool23" else .41)
        side = 1100 if name=="part" else 955
        x = max(0, min(im.width-side, im.width*cx-side/2))
        y = (im.height-side)*.43
        return im.resize((w,1080),Image.Resampling.BICUBIC,box=(x,y,x+side,y+side))
    # Keep source proportions. Match the framing across the two tool choices.
    z, ax, ay = 1,.5,.5
    if name=="library":
        z,ax,ay = 1+.18*u,0,0
    if name=="distance":
        z,ax,ay = 1+.38*u,.03,.34
    if name in ("tool23","tool27"):
        z,ax,ay = 1.25,1,.36
    if name=="result":
        z,ax,ay = 1+.13*u,1,.46
    if name=="mesh":
        z,ax,ay = 1.48,.5,.46
    if name=="stop":
        z,ax,ay = 1+.24*u,1,.36
    if name=="part":
        z,ax,ay = 1+.16*u,.28,.35
    box_w,box_h = im.width/z,im.height/z
    x,y = (im.width-box_w)*ax,(im.height-box_h)*ay
    h = 980
    size = (round(h*im.width/im.height),h)
    patch = im.resize(size,Image.Resampling.BICUBIC,box=(x,y,x+box_w,y+box_h))
    board = card().copy()
    board.paste(patch,((1920-size[0])//2,50),clip(size))
    return board


def render(folder, out, mark_path, square, proof):
    shots = SHORT if square else CUT
    sources = read(folder)
    mark = Image.open(mark_path).convert("RGBA")
    if proof:
        out.mkdir(parents=True,exist_ok=True)
        for j,shot in enumerate(shots):
            for n in (shot[1]//3,shot[1]*4//5):
                frame(folder,sources,mark,shot,n,square).save(out/f"{j*100+n:04d}.jpg",quality=94)
        return
    cmd = [os.environ.get("FFMPEG","ffmpeg"),"-v","error","-y","-f","rawvideo",
           "-pix_fmt","rgb24","-s","1080x1080" if square else "1920x1080",
           "-r",str(FPS),"-i","pipe:0","-an","-c:v","libx264","-threads","4",
           "-preset","fast","-crf","16","-pix_fmt","yuv420p","-movflags","+faststart",
           "-metadata","title=QCAM | Six millimetres",
           "-metadata","comment=Simulation. OpenPocket shell by TanskiSzymon, CERN-OHL-P-2.0. https://github.com/TanskiSzymon/open-pocket",str(out)]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as proc:
        for shot in shots:
            print(shot[0],flush=True)
            for i in range(shot[1]):
                proc.stdin.write(frame(folder,sources,mark,shot,i,square).tobytes())
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Encoder failed")
    print(sum(s[1] for s in shots),"frames")


if __name__=="__main__":
    p = argparse.ArgumentParser()
    for arg in ["frames","output","mark"]:
        p.add_argument(arg,type=Path)
    p.add_argument("--square",action="store_true")
    p.add_argument("--proof",action="store_true")
    a = p.parse_args()
    render(a.frames,a.output,a.mark,a.square,a.proof)
