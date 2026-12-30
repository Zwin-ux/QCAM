/* Describe only dimensions and reference geometry already present in the checked model. */
function dimensionGuideFor(part, field, format) {
  const value = part?.[field];
  if (!(value > 0)) return null;
  const span = (view, axis, name, a, b, prefix="", circle=null) => ({
    view, axis, name, value, points:[a,b], text:prefix+format(value)+" mm", circle,
  });
  const t = part.thickness;

  if (part.kind==="plate") {
    const x=part.length/2, y=part.width/2;
    const hx=-x+part.inset_x, hy=y-part.inset_y;
    switch (field) {
      case "length": return span("top","x","Overall length",[-x,0,t],[x,0,t]);
      case "width": return span("top","y","Overall width",[0,-y,t],[0,y,t]);
      case "thickness": {
        const tangent=-x+part.corner_radius;
        return span("front","y","Plate thickness",[tangent,-y,0],[tangent,-y,t]);
      }
      case "slot_length": return span("top","x","Slot end-to-end",[-value/2,0,t],[value/2,0,t]);
      case "slot_width": return span("top","y","Slot width across its straight sides",[0,-value/2,t],[0,value/2,t]);
      case "hole_diameter":
        return span("top","x","Mounting hole diameter",[hx-value/2,hy,t],[hx+value/2,hy,t],"Ø");
      case "inset_x":
        return span("top","x","Hole-center inset from the X end",[-x,hy,t],[hx,hy,t]);
      case "inset_y":
        return span("top","y","Hole-center inset from the Y edge",[hx,hy,t],[hx,y,t]);
      case "corner_radius": {
        const d=value/Math.SQRT2;
        return span("top","radius","Outside corner radius",[x-value,y-value,t],[x-value+d,y-value+d,t],"R");
      }
      default: return null;
    }
  }

  if (part.kind==="flange") {
    const r=part.diameter/2, pitch=part.bolt_circle/2;
    const circle = {radius:pitch,z:t,count:part.bolt_count};
    switch (field) {
      case "diameter": return span("top","x","Outside diameter",[-r,0,t],[r,0,t],"Ø");
      case "thickness": return span("front","y","Flange thickness",[-r,0,0],[-r,0,t]);
      case "bore_diameter":
        return span("top","x","Bore diameter",[-value/2,0,t],[value/2,0,t],"Bore Ø");
      case "bolt_circle":
        return span("top","x","Pitch circle diameter",[-pitch,0,t],[pitch,0,t],"PCD Ø",circle);
      case "hole_diameter":
        return span("top","x","Bolt hole diameter at the +X position",[pitch-value/2,0,t],[pitch+value/2,0,t],"Ø");
      case "bolt_count":
        return {view:"top",axis:"count",name:"Equally spaced bolt holes",value,text:format(value)+" holes",circle};
      default: return null;
    }
  }

  if (part.kind==="angle") {
    const x=part.length/2, h=part.height, w=part.width;
    const hx=-x+part.inset_x, hz=(h+t)/2;
    switch (field) {
      case "length": return span("front","x","Overall length",[-x,0,h],[x,0,h]);
      case "width": return span("right","x","Overall base width",[x,0,0],[x,w,0]);
      case "height": return span("right","y","Overall height from the bottom face",[x,0,0],[x,0,h]);
      case "thickness": return span("right","y","Common wall thickness at the base toe",[x,w,0],[x,w,t]);
      case "hole_diameter":
        return span("front","x","Upright mounting hole diameter",[hx-value/2,0,hz],[hx+value/2,0,hz],"Ø");
      case "inset_x":
        return span("front","x","Upright hole-center inset from the X end",[-x,0,hz],[hx,0,hz]);
      default: return null;
    }
  }
  return null;
}

function createRuler(svg, note, toggle, chooseView, format) {
  const ns = "http://www.w3.org/2000/svg";
  const canvas = svg.previousElementSibling;
  const controls = [...svg.parentElement.querySelectorAll("nav,.viewtools,#axes,#expand")];
  const views = {top:"Top",front:"Front",right:"Right"};
  let active = false, spec = null, field = "", draftMessage = "", frame = null;

  function element(name, attributes, text) {
    const result = document.createElementNS(ns,name);
    for (const [key,val] of Object.entries(attributes)) result.setAttribute(key,String(val));
    if (text!==undefined) result.textContent=text;
    return result;
  }

  function line(x1,y1,x2,y2,style) {
    return element("line",{x1,y1,x2,y2,class:style});
  }

  function witness([cx,cy]) {
    return element("circle",{class:"witness",cx,cy,r:2.3});
  }

  function caption(x,y,text,vertical=false) {
    const attrs = {x,y,"text-anchor":"middle","dominant-baseline":"central"};
    if (vertical) attrs.transform = "rotate(-90 "+x+" "+y+")";
    return element("text",attrs,text);
  }

  function status(text="", detail=text) {
    note.hidden = !text;
    note.textContent = text;
    note.title = detail;
  }

  function freeArea() {
    const area = canvas.getBoundingClientRect();
    const occupied = controls.map(item=>item.getBoundingClientRect()).filter(rect=>rect.width && rect.height);
    return (x1,y1,x2,y2)=>{
      if (x1<0 || y1<0 || x2>area.width || y2>area.height) return false;
      return occupied.every(b=>area.left+x2<=b.left || area.left+x1>=b.right
        || area.top+y2<=b.top || area.top+y1>=b.bottom);
    };
  }

  function horizontal([a,b], text, free) {
    const [x1,x2]=[Math.min(a[0],b[0]),Math.max(a[0],b[0])];
    const [,top,,bottom]=frame.bounds;
    const half=text.length*3+2, mid=(x1+x2)/2;
    const bands=[top-6,bottom+6];
    if (a[1]+b[1]>top+bottom) bands.reverse();
    for (const y of bands) {
      for (const x of [mid,x2-half-5,x1+half+5,x2+half+7,x1-half-7,frame.width/2]) {
        if (!free(x-half,y-6,x+half,y+6) ||
            !free(Math.min(x1,x-half),y-3,Math.max(x2,x+half),y+3)) continue;
        const thin = x2-x1<2*half+6;
        if (thin && x-half<x2 && x+half>x1) continue;
        const items = [
          line(a[0],a[1],a[0],y,"extension"), line(b[0],b[1],b[0],y,"extension"),
          line(x1,y-2.5,x1,y+2.5,"tick"), line(x2,y-2.5,x2,y+2.5,"tick"),
        ];
        const from=Math.min(x1,x-half), to=Math.max(x2,x+half);
        if (from<x-half) items.push(line(from,y,x-half,y,"dimension"));
        if (to>x+half) items.push(line(x+half,y,to,y,"dimension"));
        items.push(caption(x,y,text));
        return items;
      }
    }
    return null;
  }

  function vertical([a,b], text, free) {
    const [y1,y2]=[Math.min(a[1],b[1]),Math.max(a[1],b[1])];
    const [left,,right]=frame.bounds;
    const half=text.length*3+2;
    const bands=[[left-6,left-16],[right+6,right+16]];
    if (a[0]+b[0]>left+right) bands.reverse();
    for (const [x,labelX] of bands) {
      const mid=(y1+y2)/2;
      if (!free(labelX-6,mid-half,labelX+6,mid+half) || !free(x-2,y1-1,x+2,y2+1)) continue;
      return [
        line(a[0],a[1],x,a[1],"extension"), line(b[0],b[1],x,b[1],"extension"),
        line(x,y1,x,y2,"dimension"),line(x-2.5,y1,x+2.5,y1,"tick"),line(x-2.5,y2,x+2.5,y2,"tick"),
        caption(labelX,mid,text,true),
      ];
    }
    return null;
  }

  function detailCaption(text, free, rightEdge=false) {
    const [,top,,bottom]=frame.bounds;
    const half=text.length*3+2;
    const xs = rightEdge ? [frame.width-half-4,frame.width/2,half+4] :
      [frame.width/2,frame.width-half-4,half+4];
    for (const y of [top-6,bottom+6]) {
      for (const x of xs) {
        if (free(x-half,y-6,x+half,y+6)) return [x,y,half];
      }
    }
    return null;
  }

  function radial([center,rim], text, free) {
    const label = detailCaption(text,free,true);
    if (!label) return null;
    const [x,y,half] = label;
    const anchor = rim[0] < x ? x-half : x+half;
    return [
      line(center[0],center[1],rim[0],rim[1],"dimension"),
      line(rim[0],rim[1],anchor,y,"extension"), caption(x,y,text),
    ];
  }

  function boltMarks(circle) {
    const {radius,z,count} = circle;
    const [cx,cy] = frame.project([0,0,z]);
    const rx = Math.abs(frame.project([radius,0,z])[0]-cx);
    const ry = Math.abs(frame.project([0,radius,z])[1]-cy);
    const marks = [element("ellipse",{class:"datum",cx,cy,rx,ry})];
    for (let i=0;i<count;++i) {
      const a = i*2*Math.PI/count;
      marks.push(witness(frame.project([radius*Math.cos(a),radius*Math.sin(a),z])));
    }
    return marks;
  }

  function draw() {
    svg.setAttribute("hidden","");
    status();
    if (!active || !spec) return;
    const guide = dimensionGuideFor(spec,field,format);
    if (!guide) {
      status("No guide","The selected dimension is absent from this model.");
      return;
    }
    if (!frame || !frame.steady) return;
    if (frame.view!==guide.view) {
      const name=views[guide.view];
      status(name+" view","Choose "+name+" view to see this dimension.");
      return;
    }

    const {width,height} = frame;
    const free=freeArea();
    const points=guide.points?.map(frame.project) || [];
    if (points.some(([x,y])=>x<2 || y<2 || x>width-2 || y>height-2)) {
      status("Fit for guide","Fit the part to see the exact dimension endpoints.");
      return;
    }
    let pieces;
    if (guide.axis==="x") pieces = horizontal(points,guide.text,free);
    else if (guide.axis==="y") pieces = vertical(points,guide.text,free);
    else if (guide.axis==="radius") pieces = radial(points,guide.text,free);
    else {
      const label = detailCaption(guide.text,free);
      if (label) pieces = [caption(label[0],label[1],guide.text)];
    }
    if (!pieces) {
      status("Fit for guide","Fit the part to leave space for its dimension label.");
      return;
    }
    if (guide.circle) pieces.unshift(...boltMarks(guide.circle));
    if (!guide.circle) pieces.push(...points.map(witness));

    const units=guide.axis==="count" ? " holes" : " mm";
    svg.setAttribute("aria-label",guide.name+". Current "+format(guide.value)+units+"."+
      (draftMessage ? " "+draftMessage : ""));
    svg.setAttribute("viewBox","0 0 "+width+" "+height);
    svg.dataset.field = field;
    svg.dataset.value = String(guide.value);
    svg.replaceChildren(...pieces);
    svg.removeAttribute("hidden");
    if (draftMessage) status("Draft only",draftMessage+" The guide shows the current model.");
  }

  function align() {
    const guide = dimensionGuideFor(spec,field,format);
    if (active && guide && frame?.view!==guide.view) chooseView(guide.view);
  }

  toggle.addEventListener("click",()=>{
    active = !active;
    toggle.setAttribute("aria-pressed",String(active));
    align();
    draw();
  });

  return {
    align,
    select(next,nextField,nextDraftMessage) {
      if (spec!==next) frame = null;
      spec = next;
      field = nextField;
      draftMessage = nextDraftMessage;
      draw();
    },
    update(next) {
      frame = next;
      if (active) draw();
    },
  };
}
