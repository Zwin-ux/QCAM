// Orthographic part inspection. The fourth output byte is the visible group id.
#include <metal_stdlib>
using namespace metal;

struct Project {float4 screen, focus, right, up, eye, quality;};
struct Vertex {float4 point,normal;};
struct Body {float4 offset,surface;};
struct Raster {float4 position [[position]]; float3 normal; float id [[flat]];};
constant float3 keyLight = float3(-.47766f,-.3753f,.79434f);

inline float3 lightFrame(float3 p){
    float3 x=normalize(cross(float3(0,0,1),keyLight));
    float3 y=cross(keyLight,x);
    return float3(dot(p,x),dot(p,y),dot(p,keyLight));
}
inline float4 lightClip(float3 p,float radius){
    return float4(lightFrame(p)*float3(1.f,1.f,-.45f)/radius+float3(0.f,0.f,.5f),1.f);
}
inline uint partIndex(float id,constant Project &u){
    return uint(isfinite(id)?clamp(id,0.f,u.quality.w-1):0.f);
}
inline bool hidePart(float g, uint id,constant Project &u){
    // Negative group IDs encode a two-body study. Equal IDs show the common solid.
    if(u.up.w < 0.f) return float(id+1) != -u.up.w && float(id+1) != u.eye.w;
    return (u.up.w>0.f && u.up.w!=g) || (u.eye.w>0.f && u.eye.w!=float(id+1));
}
vertex float4 shadowVertex(uint idx [[vertex_id]],device const Vertex *v [[buffer(0)]],
                     device const Body *parts [[buffer(1)]],constant Project &u [[buffer(2)]]) {
    Vertex vert=v[idx];
    uint id=partIndex(vert.point.w,u);
    Body part=parts[id];
    if(hidePart(part.offset.w,id,u))return float4(2,2,2,1);
    float3 p=vert.point.xyz+part.offset.xyz*u.screen.w-u.focus.xyz;
    return lightClip(p,u.focus.w);
}
vertex Raster modelVertex(uint idx [[vertex_id]],device const Vertex *v [[buffer(0)]],
                     device const Body *parts [[buffer(1)]],constant Project &u [[buffer(2)]]) {
    Vertex vert=v[idx];
    uint id=partIndex(vert.point.w,u);
    Body part=parts[id];
    float3 p=vert.point.xyz+part.offset.xyz*u.screen.w-u.focus.xyz;
    float2 xy=float2(dot(p,u.right.xyz),dot(p,u.up.xyz))*2.f/u.screen.z;
    xy.y*=u.screen.x/u.screen.y;
    Raster q;
    q.position=hidePart(part.offset.w,id,u) ? float4(2,2,2,1):
        float4(xy,.5f-.45f*dot(p,u.eye.xyz)/u.focus.w,1.f);
    q.normal=vert.normal.xyz;
    q.id=float(id+1);
    return q;
}
fragment half4 modelSurface(Raster in [[stage_in]]) {
    return half4(half3(normalize(in.normal)),half(in.id));
}

inline float shadow(depth2d<float,access::read> tex, float3 p, float radius, float width,float bias, int count){
    float3 projected=lightClip(p,radius).xyz;
    float size=tex.get_width();
    float2 point=(projected.xy*float2(.5f,-.5f)+.5f)*size;
    if(any(point<1.f)||any(point>size-2.f))return 0.f;
    float hit=0;
    float2 d=float2(.83147f,.55557f);
    for(int i=0;i<count;++i){
        d=float2(-.737369f*d.x+.67549f*d.y,-.67549f*d.x-.737369f*d.y);
        float2 coord=point+d*(width*sqrt((float(i)+.5f)/float(count)));
        if(all(coord>=0.f)&&all(coord<size)){
            float depth=tex.read(uint2(coord));
            if(depth<1.f)hit+=step(depth+bias,projected.z);
        }
    }
    return hit/float(count);
}

inline float ambient(depth2d<float,access::read> z, int2 coord,float depth,
                      float3 normal, constant Project &u) {
    float pixel=u.screen.z/u.screen.x;
    float radius=min(.088f*u.focus.w,42.f*pixel);
    int samples=u.quality.x>.5f?24:8;
    float phase=fract(dot(float2(coord),float2(.7548776662f,.56984029f)))*6.2831853f;
    float2 dir=float2(cos(phase),sin(phase));
    float sum=0.f;
    for (int i=0;i<samples;i++){
        dir=float2(-.737369f*dir.x+.67549f*dir.y,-.67549f*dir.x-.737369f*dir.y);
        float t=(float(i)+.5f)/float(samples);
        int2 delta=int2(round(dir*(1.5f+t*t*radius/pixel)));
        int2 other=coord+delta;
        if(any(other<0)||any(other>=int2(u.screen.xy)))continue;
        float neighbor=z.read(uint2(other));
        if(neighbor>=.99999f)continue;
        float3 diff=u.right.xyz*(float(delta.x)*pixel)-u.up.xyz*(float(delta.y)*pixel)
                    +u.eye.xyz*((depth-neighbor)*u.focus.w/.45f);
        float distance=max(length(diff),.001f);
        sum+=max(0.f,dot(normal,diff)/distance-.07f)*(1.f-smoothstep(.08f*radius,1.25f*radius,distance));
    }
    return clamp(1.f-sum*(2.2f/float(samples)),.38f,1.f);
}

inline float3 surface(float3 tint,float rough,float3 n,float3 eye,float ao,float shade){
    float facing=saturate(dot(n,eye));
    float3 l=keyLight;
    float3 bounce=normalize(float3(.8f,.46f,.57f));
    float3 reflection=reflect(-eye,n);
    float top=smoothstep(-.86f,.87f,n.z);
    float key=max(dot(n,l),0.f)*(1.f-.76f*shade);
    float back=max(dot(n,bounce),0.f);
    float3 pigment=pow(tint,float3(2.2f));
    float metal=1.f-smoothstep(.265f,.39f,rough);
    float3 diffuse=(mix(float3(.35f,.38f,.46f),float3(.80f,.85f,.94f),top)
                    +float3(.84f,.82f,.78f)*key+float3(.17f,.19f,.23f)*back);
    float band=pow(saturate(dot(reflection,normalize(float3(.65f,-.37f,.68f)))),14.f);
    float broad=pow(saturate(dot(reflection,normalize(float3(-.65f,.7f,.2f)))),7.f);
    float glint=pow(saturate(dot(reflection,l)),mix(136.f,12.f,rough))*(1.f-shade);
    float fresnel=pow(1.f-facing,4.f);
    float sheen=(.17f*band+.095f*broad+.3f*glint)*(.40f+metal*.89f);
    float3 specular=mix(float3(1.f),float3(.42f,.53f,.92f)+.45f*tint,.28f);
    if(rough<.2f){
        sheen+=.24f*(1.f-smoothstep(.015f,.095f,abs(reflection.x+.4f*reflection.z-.2f)));
        fresnel*=1.85f;
    }
    float3 rgb=pigment*diffuse*(.96f-.20f*metal);
    rgb+=specular*(sheen+.155f*fresnel*(.88f-rough));
    rgb*=ao*(1.f-.15f*shade);
    float3 shoulder=max(rgb-.68f,0.f);
    rgb=min(rgb,.68f)+.32f*(1.f-exp(-3.1f*shoulder));
    return pow(saturate(rgb),float3(1.f/2.2f));
}

// Resolve creases, occluding contours and depth steps from the visible surface.
// The depth comparison is scaled by a pixel in model space, so zooming does
// not turn individual tessellation triangles into outline geometry.
inline float contour(texture2d<half,access::read> info,depth2d<float,access::read> z,
                     int2 at,float depth,float3 n,constant Project &u) {
    const int2 delta[4]={int2(1,0),int2(-1,0),int2(0,-1),int2(0,1)};
    float tolerance=u.screen.z/u.screen.x;
    float a=0.f;
    for(int j=0;j<4;++j){
        int2 p=at+delta[j];
        if(any(p<0)||any(p>=int2(u.screen.xy)))continue;
        float4 nearInfo=float4(info.read(uint2(p)));
        if(nearInfo.w<.5f)return .68f;
        float3 normal=normalize(nearInfo.xyz);
        float crease=1.f-smoothstep(.67f,.88f,abs(dot(n,normal)));
        float3 v=u.right.xyz*(float(delta[j].x)*tolerance)
            -u.up.xyz*(float(delta[j].y)*tolerance)+u.eye.xyz*((depth-z.read(uint2(p)))*u.focus.w/.45f);
        float step=smoothstep(1.2f*tolerance,3.f*tolerance,abs(dot(v,n)));
        a=max(a,max(.37f*crease,.51f*step));
    }
    return a;
}

kernel void illuminate(texture2d<half,access::read> info [[texture(0)]],
                       depth2d<float,access::read> distance [[texture(1)]],
                       depth2d<float,access::read> sun [[texture(2)]],
                       device uchar4 *image [[buffer(0)]],device const Body *parts [[buffer(1)]],
                       constant Project &u [[buffer(2)]],uint2 gid [[thread_position_in_grid]]){
    if(any(gid>=uint2(u.screen.xy)))return;
    float2 coord=float2(gid)+.5f;
    float2 xy=(coord-u.screen.xy*.5f)*float2(1,-1)*u.screen.z/u.screen.x;
    float3 start=u.right.xyz*xy.x+u.up.xyz*xy.y;
    float z=distance.read(gid);
    float4 result=float4(info.read(gid));
    float3 color;
    bool manual=(uint(u.quality.y)&4u)!=0u;
    uint group=0;
    if(result.w<.5f){
        float2 uv=coord/u.screen.xy;
        color=mix(float3(.981f,.985f,.998f),float3(.915f,.935f,.966f),saturate(.1f+.62f*uv.y+.31f*uv.x));
        if((uint(u.quality.y)&1u)!=0u) {
            float dotSize=max(1.f,u.screen.x/1350.f);
            float2 dots=(fract((coord-u.screen.xy*.5f)/(26.f*dotSize)+.5f)-.5f)*26.f;
            color-=(1.f-smoothstep(.22f,1.15f,length(dots)))*.18f;
        }
        if(u.eye.z>.12f){
            float3 p=start+u.eye.xyz*((u.quality.z-u.focus.z-start.z)/u.eye.z);
            float sh=shadow(sun,p,u.focus.w,22.f,.002f,u.quality.x>.5f?24:6);
            color*=1.f-((manual ? .24f : .092f)*smoothstep(.12f,.43f,u.eye.z))*sh;
        }
    } else {
        uint id=partIndex(result.w-1.f,u);
        Body b=parts[id];
        group=uint(clamp(b.offset.w,0.f,254.f));
        float3 n=normalize(result.xyz);
        if(dot(n,u.eye.xyz)<0)n=-n;
        float3 p=start+u.eye.xyz*((.5f-z)*u.focus.w/.45f);
        float ao=ambient(distance,int2(gid),z,n,u);
        float occlusion=shadow(sun,p+n*u.focus.w*.0016f,u.focus.w,2.2f,.00145f,u.quality.x>.5f?13:4);
        float4 finish=b.surface;
        if(u.up.w<0.f) {
            finish=float(id+1)==u.eye.w && -u.up.w!=u.eye.w ?
                float4(.12f,.34f,.92f,.18f) : float4(1.f,.49f,.075f,.13f);
        }
        color=surface(finish.rgb,finish.w,n,u.eye.xyz,ao,occlusion);
        if(manual) {
            float3 r=reflect(-u.eye.xyz,n);
            float strip=saturate(1.f-abs(.76f*r.x+.65f*r.y-.34f)/(.12f+.48f*finish.w));
            float flash=1.f-smoothstep(.01f,.32f,abs(coord.x/u.screen.x+.16f*coord.y/u.screen.y-.47f));
            color*=mix(.63f,1.f,abs(n.z))*(.92f+.13f*flash);
            color+=float3(.08f,.18f,.35f)*strip*strip*(1.f-abs(n.z))*ao;
        }
        if((uint(u.quality.y)&2u)!=0u){
            float3 ink=float3(.055f,.092f,.154f);
            if(manual && n.z>.7f && u.eye.z>.1f && u.eye.z<.98f && dot(finish.rgb,float3(1.f))<1.65f)
                ink=float3(.66f,.89f,1.f);
            color=mix(color,ink,contour(info,distance,int2(gid),z,n,u));
        }
        if(u.right.w>0 && u.up.w==0 && u.eye.w==0){
            if(group==uint(u.right.w)){
                color=mix(color,float3(.10f,.34f,.98f),.18f);
            }else{
                float gray=dot(color,float3(.26f,.64f,.1f));
                color=mix(color,float3(gray*.64f+.34f),.68f);
            }
        }
    }
    image[gid.y*uint(u.screen.x)+gid.x]=uchar4(uchar3(saturate(color)*255.f+.5f),uchar(group));
}
