// QCAM studio. Analytic surfaces generated from the part recipe, in millimetres.
#include <metal_stdlib>
using namespace metal;

struct Lens {
    float4 size;     // output width, height, samples, staged bore removal
    float4 eye;      // camera xyz, horizontal frame width at the target
    float4 focus;    // target xyz, active cut depth fraction
    float4 shift;    // frame offsets, active bore bit plus one, completed bore mask
    float4 stage;    // family, stock finish, bright room, table height
    float4 view;     // high definition, grid, right.x, right.y
    float4 plate;    // length or diameter, width, thickness, outer radius
    float4 mounts;   // hole diameter, x/y inset, overall angle height
    float4 arcs;     // slot length, width, center bore diameter, bolt circle
    float4 lights;   // bolt count, key orbit, exposure, line drawing
};

constant float pi = 3.14159265359f;

struct Bore {
    float2 center;
    float radius;
};

struct Removal {
    bool enabled;
    bool slotted;
    uint complete;
    bool activeSlot;
    Bore active;
    float floor;
};

inline float2 turn(float2 p, float a) {
    float s=sin(a), c=cos(a);
    return float2(p.x*c-p.y*s,p.y*c+p.x*s);
}

inline float join(float2 d) {
    return min(max(d.x,d.y),0.f)+length(max(d,0.f));
}

inline float box3(float3 p, float3 b) {
    float3 d = abs(p) - b;
    return min(max(d.x,max(d.y,d.z)),0.f)+length(max(d,0.f));
}

inline float plateDistance(float3 p, constant Lens &s) {
    float2 h=s.plate.xy*.5f;
    float r=s.plate.w;
    float2 d=abs(p.xy)-h+r;
    float profile=join(d)-r;
    float hole=length(abs(p.xy)-h+s.mounts.yz)-s.mounts.x*.5f;
    profile = s.mounts.x>0 ? max(profile,-hole) : profile;
    if(s.arcs.y>0) {
        float straight=(s.arcs.x-s.arcs.y)*.5f;
        float slot=length(float2(max(abs(p.x)-straight,0.f),p.y))-s.arcs.y*.5f;
        profile=max(profile,-slot);
    }
    return join(float2(profile,abs(p.z-s.plate.z*.5f)-s.plate.z*.5f));
}

inline float flangeDistance(float3 p, constant Lens &s) {
    float radial=length(p.xy);
    float profile=radial-s.plate.x*.5f;
    if (s.arcs.z>0) profile=max(profile,s.arcs.z*.5f-radial);
    if(s.lights.x>0) {
        float angle=2*pi/s.lights.x;
        float theta=round(atan2(p.y,p.x)/angle)*angle;
        float hole=length(p.xy-s.arcs.w*.5f*float2(cos(theta),sin(theta)))-s.mounts.x*.5f;
        profile=max(profile,-hole);
    }
    return join(float2(profile,abs(p.z-s.plate.z*.5f)-s.plate.z*.5f));
}

inline float angleDistance(float3 p, constant Lens &s) {
    float l=s.plate.x, w=s.plate.y, t=s.plate.z, h=s.mounts.w;
    float3 halfA=float3(l,w,t)*.5f;
    float3 halfB=float3(l,t,h)*.5f;
    float a=box3(p-float3(0,halfA.yz),halfA);
    float b=box3(p-float3(0,halfB.yz),halfB);
    if(s.mounts.x>0) {
        float x=abs(p.x)-.5f*l+s.mounts.y;
        float r=s.mounts.x*.5f;
        a=max(a,r-length(float2(x,p.y-(w+t)*.5f)));
        b=max(b,r-length(float2(x,p.z-(h+t)*.5f)));
    }
    return min(a,b);
}

inline Bore bolt(uint index, constant Lens &s) {
    float angle=float(index)*(2*pi/s.lights.x);
    return {s.arcs.w*.5f*float2(cos(angle),sin(angle)),s.mounts.x*.5f};
}

inline Bore mount(uint index, constant Lens &s) {
    float2 signs=float2(index&2u?1.f:-1.f,index&1u?1.f:-1.f);
    return {signs*(s.plate.xy*.5f-s.mounts.yz),s.mounts.x*.5f};
}

inline Removal setupRemoval(constant Lens &s) {
    Removal cut={false,false,0u,false,{float2(0),0.f},0.f};
    bool flange=s.stage.x==1.f;
    bool plate=s.stage.x==0.f;
    bool slotted=plate && s.arcs.y>0.f && s.arcs.x>s.arcs.y;
    cut.enabled=s.size.w==1.f && (flange || plate);
    if (!cut.enabled) return cut;
    cut.slotted=slotted;
    uint boltCount=uint(clamp(s.lights.x,0.f,16.f));
    uint supported=s.mounts.x>0.f ? ((1u<<(flange?boltCount+1u:5u))-2u) : 0u;
    if ((flange && s.arcs.z>0.f) || slotted) supported|=1u;
    cut.complete=uint(clamp(s.shift.w,0.f,131071.f))&supported;
    uint code=uint(clamp(s.shift.z,0.f,17.f));
    if (code==0u || s.focus.w<=0.f) return cut;
    uint bit=code-1u;
    uint flag=1u<<bit;
    if (!(supported&flag) || (cut.complete&flag)) return cut;
    if (s.focus.w>=1.f) {
        cut.complete|=flag;
        return cut;
    }
    if (bit==0u) {
        if (slotted) cut.activeSlot=true;
        else cut.active={float2(0),s.arcs.z*.5f};
    } else cut.active=flange ? bolt(bit-1u,s) : mount(bit-1u,s);
    cut.floor=s.plate.z*(1.f-s.focus.w);
    return cut;
}

inline float circleDistance(float2 p, Bore bore) {
    return length(p-bore.center)-bore.radius;
}

inline float slotDistance(float2 p, constant Lens &s) {
    float straight=(s.arcs.x-s.arcs.y)*.5f;
    return length(float2(max(abs(p.x)-straight,0.f),p.y))-s.arcs.y*.5f;
}

inline Bore closestThrough(float2 p, constant Lens &s, Removal cut) {
    Bore nearest={float2(0),(s.stage.x==1.f && (cut.complete&1u)!=0u)?s.arcs.z*.5f:0.f};
    uint holes=cut.complete>>1u;
    if (!holes) return nearest;
    float best=nearest.radius>0.f ? circleDistance(p,nearest) : 1.e5f;
    if (s.stage.x==1.f) {
        // The equally spaced bolts share one pitch radius. Check the first
        // enabled site clockwise and counterclockwise from this angle.
        uint count=uint(s.lights.x);
        float sector=atan2(p.y,p.x)*s.lights.x/(2*pi);
        if (sector<0.f) sector+=s.lights.x;
        uint floorSector=min(uint(sector),count-1u);
        uint lower=holes&((1u<<(floorSector+1u))-1u);
        uint higher=holes&~((1u<<(floorSector+1u))-1u);
        uint before=31u-clz(lower?lower:holes);
        uint after=ctz(higher?higher:holes);
        float clockwise=sector-float(before);
        float counterclockwise=float(after)-sector;
        if (clockwise<0.f) clockwise+=s.lights.x;
        if (counterclockwise<0.f) counterclockwise+=s.lights.x;
        Bore candidate=bolt(clockwise<=counterclockwise?before:after,s);
        return circleDistance(p,candidate)<best ? candidate : nearest;
    }
    for (uint index=0;index<4u;index++) {
        if (!(holes&(1u<<index))) continue;
        Bore candidate=mount(index,s);
        float distance=circleDistance(p,candidate);
        if (distance<best) {
            nearest=candidate;
            best=distance;
        }
    }
    return nearest;
}

inline bool hasActive(Removal cut) {
    return cut.activeSlot || cut.active.radius>0.f;
}

inline float activeWallDistance(float2 p, constant Lens &s, Removal cut) {
    if (cut.activeSlot) return slotDistance(p,s);
    return cut.active.radius>0.f ? circleDistance(p,cut.active) : 1.e5f;
}

inline float activeDistance(float3 p, constant Lens &s, Removal cut) {
    if (!hasActive(cut)) return 1.e5f;
    // Extend the subtracting volume above the stock to avoid a coincident lid.
    return join(float2(activeWallDistance(p.xy,s,cut),cut.floor-p.z));
}

inline float stockDistance(float3 p, constant Lens &s, float through, float active) {
    float profile;
    if (s.stage.x==1.f) profile=length(p.xy)-s.plate.x*.5f;
    else {
        float r=s.plate.w;
        profile=join(abs(p.xy)-s.plate.xy*.5f+r)-r;
    }
    float slab=abs(p.z-s.plate.z*.5f)-s.plate.z*.5f;
    return max(join(float2(max(profile,-through),slab)),-active);
}

inline float2 scene(float3 p, constant Lens &s, Removal cut) {
    float d;
    if (cut.enabled) {
        Bore bore=closestThrough(p.xy,s,cut);
        float through=bore.radius>0.f ? circleDistance(p.xy,bore) : 1.e5f;
        if (cut.slotted && (cut.complete&1u)!=0u) through=min(through,slotDistance(p.xy,s));
        d=stockDistance(p,s,through,activeDistance(p,s,cut));
    } else if (s.stage.x==1.f) d=flangeDistance(p,s);
    else if (s.stage.x==2.f) d=angleDistance(p,s);
    else d=plateDistance(p,s);
    return float2(d,s.stage.y);
}

inline float noise(float2 p) {
    float3 a=fract(float3(p.xyx)*float3(.1031f,.103f,.0973f));
    a+=dot(a,a.yzx+33.33f);
    return fract((a.x+a.y)*a.z);
}

inline float grain(float2 p){
    float2 a=floor(p), f=fract(p);
    f=f*f*(3.f-2.f*f);
    float left=mix(noise(a),noise(a+float2(0,1)),f.y);
    float right=mix(noise(a+float2(1,0)),noise(a+1.f),f.y);
    return mix(left,right,f.x);
}

inline float3 normalAt(float3 p, constant Lens &s, Removal cut, float eps) {
    float3 u=float3(eps,0,0);
    float3 normal=float3(scene(p+u.xyy,s,cut).x-scene(p-u.xyy,s,cut).x,
                         scene(p+u.yxy,s,cut).x-scene(p-u.yxy,s,cut).x,
                         scene(p+u.yyx,s,cut).x-scene(p-u.yyx,s,cut).x);
    return normalize(normal+float3(0,0,1.e-9f));
}

inline float shadow(float3 pos, float3 dir, constant Lens &s, Removal cut, float radius) {
    float r=1.f,t=.09f;
    for (int i=0; i<24; i++) {
        float d=scene(pos+t*dir,s,cut).x;
        if(d<.002f)return .02f;
        r=min(r,radius*d/t);
        t+=clamp(d,.1f,8.f);
        if(t>66.f)break;
    }
    return smoothstep(.0f,1.f,r);
}

inline float accessibility(float3 pos, float3 n, constant Lens &s, Removal cut) {
    float a=0.f;
    float h=.25f;
    for (int i=0;i<6;i++) {
        a+=clamp(1.f-scene(pos+n*h,s,cut).x/h,0.f,1.f);
        h*=2.36f;
    }
    return clamp(exp(-a*.35f),.18f,1.f);
}

inline float wallExit(float3 p, float3 ray, Bore bore) {
    float a=dot(ray.xy,ray.xy);
    if (a<1.e-12f) return 1.e5f;
    float2 q=p.xy-bore.center;
    float b=dot(q,ray.xy), c=dot(q,q)-bore.radius*bore.radius;
    float root=sqrt(max(0.f,b*b-a*c));
    return b>0.f ? -c/(b+root) : (root-b)/a;
}

inline float diskExit(float2 p, float2 v, float a, float2 center, float radius) {
    float2 q=p-center;
    float b=dot(q,v), c=dot(q,q)-radius*radius;
    float disc=b*b-a*c;
    if (disc<0.f) return 0.f;
    float root=sqrt(disc);
    if (b>0.f) return c<=0.f ? -c/(b+root) : 0.f;
    return (root-b)/a;
}

inline float slotExit(float3 p, float3 ray, constant Lens &s) {
    float2 v=ray.xy;
    float a=dot(v,v);
    if (a<1.e-12f) return 1.e5f;
    float radius=s.arcs.y*.5f;
    float straight=(s.arcs.x-s.arcs.y)*.5f;
    float best=max(
        diskExit(p.xy,v,a,float2(-straight,0.f),radius),
        diskExit(p.xy,v,a,float2(straight,0.f),radius)
    );
    float tmin=-1.e5f, tmax=1.e5f;
    if (abs(v.x)<1.e-12f) {
        if (abs(p.x)>straight) return best;
    } else {
        float t0=(-straight-p.x)/v.x, t1=(straight-p.x)/v.x;
        tmin=max(tmin,min(t0,t1));
        tmax=min(tmax,max(t0,t1));
    }
    if (abs(v.y)<1.e-12f) {
        if (abs(p.y)>radius) return best;
    } else {
        float t0=(-radius-p.y)/v.y, t1=(radius-p.y)/v.y;
        tmin=max(tmin,min(t0,t1));
        tmax=min(tmax,max(t0,t1));
    }
    if (tmax>=max(tmin,0.f)) best=max(best,tmax);
    return best;
}

inline float3 cast(float3 o, float3 d, constant Lens &s, Removal cut, float start, float stop) {
    float t=start;
    for(int i=0;i<125;i++){
        float3 p=o+d*t;
        float distance;
        if (cut.enabled) {
            Bore bore=closestThrough(p.xy,s,cut);
            float throughHole=bore.radius>0.f ? circleDistance(p.xy,bore) : 1.e5f;
            float throughSlot=(cut.slotted && (cut.complete&1u)!=0u) ? slotDistance(p.xy,s) : 1.e5f;
            float through=min(throughHole,throughSlot);
            float active=activeDistance(p,s,cut);
            distance=stockDistance(p,s,through,active);
            // A deep narrow bore or slot otherwise advances only one radius at a time.
            // Nothing can be hit until the ray exits this known empty volume.
            if (throughSlot<-.0035f) distance=max(distance,slotExit(p,d,s));
            else if (throughHole<-.0035f) distance=max(distance,wallExit(p,d,bore));
            else if (active<-.0035f) {
                float plane=d.z<0.f ? (cut.floor-p.z)/d.z : 1.e5f;
                float wall=cut.activeSlot ? slotExit(p,d,s) : wallExit(p,d,cut.active);
                distance=max(distance,min(wall,plane));
            }
        } else distance=scene(p,s,cut).x;
        if(distance<.0035f) return float3(t,s.stage.y,i);
        t+=distance;
        if(t>stop)break;
    }
    return float3(1.e5f,-1,0);
}
// Broad rectangular emitters and a dark flag give flat metal a defined edge.
inline float band(float x, float w, float soft){
    return 1.f-smoothstep(max(.0f,w-soft),w+soft,abs(x));
}

inline float3 enclosure(float3 r, float rough, float sweep, float bright) {
    float2 xy=turn(r.xy,sweep);
    r.xy=xy;
    float3 sky=mix(float3(.034,.045,.068),float3(.4,.51,.68),smoothstep(-.43f,.97f,r.z));
    sky*=.55f+bright*.65f;
    float p=r.x*.91f+r.y*.22f-r.z*.31f;
    float a=band(p+.14f,.27f,rough*.86f)*smoothstep(.2f,.84f,r.z);
    float b=band(r.y+r.z*.44f+.23f,.24f,rough)*smoothstep(.01f,.78f,r.x);
    float c=band(r.z-r.y*.27f-.18f,.11f,rough*.74f)*smoothstep(.31f,.9f,-r.x);
    float d=band(r.y-r.z*.62f-.36f,.08f,rough)*smoothstep(-.16f,.75f,r.z);
    float flag=band(r.y+.09f,.115f,rough);
    sky*=.97f-.81f*flag;
    sky+=float3(1.2,1.16,1.1)*a*1.44f+float3(.84,1.,1.4)*b;
    sky+=float3(.8,1.,1.3)*c*3.2f+float3(2.f,1.92f,1.82f)*d;
    return sky;
}

inline float3 grade(float3 x) {
    x=max(x,float3(0));
    float3 result=clamp((x*(2.51f*x+.03f))/(x*(2.43f*x+.59f)+.14f),0.f,1.f);
    return pow(result,float3(.45454545f));
}

inline float3 render(float3 o, float3 rd, float2 uv, constant Lens &s, Removal cut){
    float bright=s.stage.z;
    float3 center=s.stage.x==2?float3(0,s.plate.y*.46f,s.mounts.w*.46f):float3(0,0,s.plate.z*.5f);
    float eyeDist=length(o-center);
    float3 hit=cast(o,rd,s,cut,max(.02f,eyeDist-length(s.plate.xyz)-s.mounts.w-4.f),eyeDist+length(s.plate.xyz)+s.mounts.w+4.f);
    float3 key=normalize(float3(turn(float2(-.86f,.45f),.32f+s.lights.y*.6f),1.12f));
    float3 fill=normalize(float3(.86,-.42,.53));
    if(hit.y<-.1f) {
        float2 px=uv*s.size.x;
        float fade=saturate((length(uv)-.22f)*.46f);
        float3 bg=mix(float3(.966,.975,.991),float3(.903,.927,.961),fade);
        float3 ground=o+rd*(s.stage.w-o.z)/max(abs(rd.z),.0001f)*sign(rd.z);
        float cell=s.eye.w/s.size.x;
        if (s.view.y>.5f) {
            float grid=pow(10.f,floor(log10(60.f*cell)));
            if (grid<26*cell) grid*=5.f;
            else if (grid<42*cell) grid*=2.f;
            float2 axis=abs(fract(px*cell/grid+.5f)-.5f)*grid/cell;
            float dot=1.f-smoothstep(.54f,1.36f,length(axis));
            bg=mix(bg,float3(.63,.71,.82),dot*.68f);
        }
        if(rd.z<-.04f && s.view.x>.5f && length(ground-center)<length(s.plate.xyz)*1.6f+s.mounts.w) {
            float3 up=float3(0,0,1);
            float a=accessibility(ground,up,s,cut);
            float shade=shadow(ground,key,s,cut,1.2f);
            float f=smoothstep(.04f,.46f,-rd.z);
            bg*=mix(1.f,(.90f+.1f*shade)*(.83f+.17f*a),f);
        }
        return bg;
    }
    float3 p=o+rd*hit.x;
    float3 g=normalAt(p,s,cut,.025f);
    float3 n=normalAt(p,s,cut,.24f);
    bool activeCut=hasActive(cut);
    float activeWall=activeWallDistance(p.xy,s,cut);
    bool activeFloor=activeCut && activeWall<-.004f && abs(p.z-cut.floor)<.004f;
    if (activeFloor) {
        g=float3(0,0,1);
        if (activeWall<-.24f) n=g;
    }
    float edge=saturate((1.f-dot(n,g))*9.f);
    float metalId=hit.y;
    bool cobalt=metalId==1.f;
    bool lathe=s.stage.x==1.f;
    float2 q=p.xy;
    float r=length(q);
    float theta=atan2(q.y,q.x);
    float pix=s.eye.w/s.size.x;
    float3 tangent=abs(n.z)<.82f ? normalize(cross(n,float3(0,0,1))) : float3(1,0,0);
    if(lathe && abs(n.z)>.82f && r>.001f) tangent=float3(normalize(float2(-q.y,q.x)),0.f);
    float3 across=normalize(cross(n,tangent));
    float2 materialPt=abs(n.z)>.82f?p.xy:float2(p.x+p.y,p.z);
    if(lathe)materialPt=abs(n.z)>.82f?float2(theta*r,r):float2(r*theta,p.z);
    float ml=grain(materialPt*float2(.18f,8.8f))-.5f;
    float satin=grain(materialPt*float2(.51f,28.f))-.5f;
    float fine=grain(materialPt*23.f)-.5f;
    n=normalize(n+(ml*.033f+satin*.044f+fine*.019f)*across*(.29f+.71f*exp(-pix*7.f))+
                tangent*(fine*.013f));
    float3 albedo = float3(.282,.337,.423);
    if(cobalt) albedo=float3(.019,.052,.20);
    if (activeFloor || (activeCut && abs(activeWall)<.009f && p.z>cut.floor))
        albedo*=float3(.90f,1.06f,1.08f);
    float rough=.263f+.035f*ml;
    rough=mix(rough,.095f,edge);
    float3 v = -rd;
    float grazing=pow(1.f-saturate(dot(v,n)),4.55f);
    float3 reflection=reflect(rd,n);
    float3 env=enclosure(reflection,rough,s.lights.y,bright);
    float3 f0=mix(albedo,float3(.92f),grazing*.70f);
    float rim=pow(saturate(1.f-dot(n,v)),2.85f);
    float facing=saturate(dot(n,key));
    float front=saturate(dot(n,fill));
    float shade=(facing>.001f)?shadow(p+g*.028f,key,s,cut,3.05f):1.f;
    float ao=accessibility(p+g*.025f,g,s,cut);
    float halfLight=pow(saturate(dot(n,normalize(key+v))),55.f);
    float surface=1.f+ml*.071f+satin*.038f+fine*.044f;
    float3 reflectivity=(env*.44f+float3(.62,.75,1.)*rim*.29f)*f0;
    float3 irradiance=float3(.95,.97,1.)*(.13f+.07f*bright+.13f*n.z);
    irradiance+=float3(1.,.965,.9)*(.45f*facing*shade+.58f*halfLight*shade);
    irradiance+=float3(.72,.83,1.)*.28f*front;
    float3 lit=albedo*irradiance+reflectivity;
    lit+=edge*float3(.23,.25,.32)*(.44f+facing*.65f);
    lit*=surface*ao;
    if(s.lights.w>.5f) {
        lit=mix(lit,float3(.001,.012,.045),min(.78f,edge*.9f));
    }
    return grade(lit*s.lights.z);
}


kernel void studio(device uchar4 *pixels [[buffer(0)]],constant Lens &s [[buffer(1)]],
                    uint2 pixel [[thread_position_in_grid]]) {
    if (pixel.x>=uint(s.size.x)||pixel.y>=uint(s.size.y))return;
    float3 dir=normalize(s.focus.xyz-s.eye.xyz);
    float3 right=float3(s.view.z,s.view.w,0.f);
    float3 up=cross(right,dir);
    float2 px=float2(pixel);
    uint samples=uint(s.size.z);
    float3 value=float3(0);
    float seed=noise(px*1.7f);
    Removal cut=setupRemoval(s);
    for(uint k=0;k<samples;k++){
        float2 jitter=fract(float2(.754877666f,.569840291f)*(float(k)+1.f)+seed);
        if(samples==1) jitter=float2(.5);
        float2 uv=(px+jitter-.5f*s.size.xy)/s.size.x*float2(1,-1);
        float2 f=(uv-s.shift.xy)*s.eye.w;
        float3 origin=s.eye.xyz+right*f.x+up*f.y;
        value+=render(origin,dir,uv,s,cut);
    }
    float3 finalColor=saturate(value/float(samples));
    pixels[pixel.y*uint(s.size.x)+pixel.x]=uchar4(uchar3(round(finalColor*255.f)),255);
}
