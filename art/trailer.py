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
INK, GREEN, PAPER = "#121418", "#006c59", "#f3f3f5"
# Exposures, then output frames. The plate slot and the separate reference files
# are different studies. Do not substitute the clamp sample's 42.8% here.
COUNTS = dict(home=1, new=48, part=56, measure=1, distance=1, library=1,
              dimensions=48, box=60, impact=100, stop=56, tool23=36, tool27=36,
              reach=88, finish=120, result=1, drawing=50, mesh=55, signature=90)
CUT = [
    ("impact",96,"",""),
    ("part",60,"STEP","Start with the solid."),
    ("distance",60,"Drawing","Measure 74 mm between slot centers."),
    ("library",54,"Fusion JSON","Compare a tool library."),
    ("dimensions",54,"Slot 1","Two cutters fit the 8 mm slot."),
    ("box",60,"Setup","Move the fixture closer."),
    ("stop",54,"Simulation","The holder hits on move 2 of 7."),
    ("tool23",48,"T23","18 mm projection. Motion stops."),
    ("tool27",48,"T27","24 mm projection. Same tip position."),
    ("reach",90,"",""),
    ("finish",120,"Replay","Follow all three roughing passes."),
    ("result",48,"Result","Seven moves checked in this setup."),
    ("drawing",48,"DXF","Review a separate outline."),
    ("mesh",54,"STL","Inspect an enclosure mesh."),
    ("new",66,"New","Try your own slot dimensions."),
    ("signature",96,"",""),
]
SHORT = [("impact",88,"",""),("part",42,"STEP","8 mm slot"),
         ("tool23",43,"T23","18 mm projection"),("tool27",43,"T27","24 mm projection"),
         ("reach",80,"",""),("signature",64,"","")]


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
def shade(w):
    ramp = Image.new("L",(1,1080))
    ramp.putdata([round(224*ease((y-550)/580)) for y in range(1080)])
    return ramp.resize((w,1080))


@lru_cache(None)
def card():
    board = Image.new("RGB",(1920,1080),"#f5f6f7")
    mask = Image.new("L",board.size)
    ImageDraw.Draw(mask).rounded_rectangle((180,35,1740,935),radius=22,fill=53)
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
    name, length, tag, title = shot
    t = i/(length-1)
    u = ease(t)
    fade = ease((i+1)/7)*ease((length-i)/6)
    src = groups["measure" if name=="distance" and i<14 else name]
    row = src[round(t*(len(src)-1))]
    with Image.open(folder/row["file"]) as f:
        im = f.convert("RGB")
    w = 1080 if square else 1920
    left = 60 if square else 88
    if name in ("impact","reach"):
        k = max(w/im.width,1080/im.height)
        top = (im.height-1080/k)*(.3 if name=="impact" else .51)
        x = (im.width-w/k)*(.64 if name=="impact" else .48)
        im = im.resize((w,1080),Image.Resampling.BICUBIC,box=(x,top,x+w/k,top+1080/k))
        im.paste("#0a0f14",(0,0,w,1080),shade(w))
        if name=="impact":
            logo(im,mark,left,54,58,ease((i+4)/20))
            type_on(im,left+68,84,"QCAM",43,weight=1)
        hit = ease((i-length*.58)/8)
        if name=="impact":
            line = "The cutter fits."
            sub = "The holder hits." if row["contact"] else "T23    ·    Ø6 mm    ·    18 mm projection"
            if row["contact"]:
                cx,cy = row["target"]
                cx,cy = (cx-x)*k,(cy-top)*k
                r = 14+34*(1-hit)
                draw = ImageDraw.Draw(im)
                draw.ellipse((cx-r,cy-r,cx+r,cy+r),outline="white",width=3)
                draw.ellipse((cx-4,cy-4,cx+4,cy+4),fill="white")
        else:
            line = "6 mm more reach."
            sub = "T27    ·    Ø6 mm    ·    24 mm projection"
        type_on(im,left,784,"GEOMETRY SIMULATION",26,"#d5fff1",weight=1)
        type_on(im,left-4,876+24*(1-ease(i/9)),line,82 if square else 95,"#ffffff",ease((i+2)/9),1)
        type_on(im,left,984,sub,48 if row["contact"] else 36,"#ffffff",
                hit if row["contact"] else 1,10)
        return im
    if name=="signature":
        board = Image.new("RGB",(w,1080),PAPER)
        a = ease((i+1)/23)
        if square:
            im = ImageOps.fit(im,(1080,640),method=Image.Resampling.BICUBIC)
            board.paste(im,(0,0))
            y,x = 662,292
        else:
            im.thumbnail((1500,930),Image.Resampling.LANCZOS)
            board.paste(im,(round(330+300*a),int((1080-im.height)/2)))
            x,y = 126,386
        logo(board,mark,x,y,119,a)
        type_on(board,x+137,y+56,"QCAM",103,INK,a,1)
        type_on(board,w//2 if square else x,y+196,"github.com/Zwin-ux/QCAM",
                42,GREEN,ease((i-7)/17),10,"mm" if square else "lm")
        type_on(board,w//2 if square else x,y+268,"Simulation only  ·  No machine control",
                31,"#50575c",ease((i-12)/17),0,"mm" if square else "lm")
        return board
    if square:
        cx = .24 if name=="part" else (.47 if name=="tool23" else .41)
        side = 1100 if name=="part" else 955
        x = max(0, min(im.width-side, im.width*cx-side/2))
        y = (im.height-side)*.43
        im = im.resize((w,1080),Image.Resampling.BICUBIC,box=(x,y,x+side,y+side))
        im.paste("#0a0f14",(0,0,w,1080),shade(w))
        type_on(im,58,846,tag,42,"#c8ffef",fade,1)
        type_on(im,56,948,title,77,"#ffffff",fade,1)
        return im
    if name=="library":
        z = 1.62+.24*u
        im = im.resize((1920,1080),Image.Resampling.BICUBIC,box=(0,0,1920/z,1080/z))
        type_on(im,915,445+16*(1-fade),"Fusion tool library",78,INK,fade,1)
        type_on(im,919,547,"motion-library.json",45,GREEN,fade)
        return im
    # Keep source proportions. Match the framing across the two tool choices.
    z, ax, ay = 1,.5,.5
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
    h = 890
    size = (round(h*im.width/im.height),h)
    patch = im.resize(size,Image.Resampling.BICUBIC,box=(x,y,x+box_w,y+box_h))
    board = card().copy()
    board.paste(patch,((1920-size[0])//2,28),clip(size))
    group = ImageDraw.Draw(board)
    tw = group.textlength(tag,font=font(37,1))
    total = tw+64+group.textlength(title,font=font(43,10))
    x,y = (1920-total)/2,1004+round(12*(1-fade))
    type_on(board,x,y,tag,37,GREEN,fade,1)
    type_on(board,x+tw+30,y,"·",44,"#797e82",fade)
    type_on(board,x+tw+64,y,title,43,INK,fade)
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
