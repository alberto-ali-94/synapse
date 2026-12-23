#include <metal_stdlib>
using namespace metal;

// Four 16-byte lanes, shared with NovaShaderUniforms in Swift.
struct NovaUniforms {
    float4 viewport; // drawable pixels, reserved, segments per veil
    float4 timing;   // time, turn, radius, reserved
    float4 activity; // listening, thinking, smoothed voice, line count
    float4 motion;   // center Y, speaking, radial particle travel, orbit
};

vertex float4 novaVertex(uint id [[vertex_id]]) { return float4(id == 1 ? 3 : -1, id == 2 ? 3 : -1, 0, 1); }

constant uint ribbons[6] = {0xff5036,0xffce72,0xff2954,0xc13192,0xff9542,0xff5636};
float3 rgb(uint v) { return float3(v>>16,(v>>8)&255u,v&255u)/255.f; }
float hashNova(float2 p) {
    float3 q=fract(p.xyx*float3(.1031f,.1030f,.0973f));
    q+=dot(q,q.yzx+33.33f);
    return fract((q.x+q.y)*q.z);
}
float novaScale(float2 size) { return min(size.x,size.y*.465f)*1.12f/416.f; }
fragment float4 novaFragment(float4 position [[position]], constant NovaUniforms &u [[buffer(0)]]) {
    float2 size=u.viewport.xy, uv=position.xy/size;
    // Match the desktop elliptical gradient and the orange halo under the veils.
    float2 center=uv-float2(.5f,u.motion.x-.011f);
    float d=length(center/float2(.707107f,.848528f));
    float3 sky=mix(rgb(0x32171d),rgb(0x181016),saturate(d/.40f));
    sky=mix(sky,rgb(0x0e0d12),saturate((d-.40f)/.33f));
    float r=length(position.xy-size*float2(.5f,u.motion.x))/novaScale(size);
    float level=u.activity.z;
    float x=r/(1.52f*u.timing.z);
    float halo=mix(1.f,.459f,saturate(x/.21f));
    halo=mix(halo,.133f,saturate((x-.21f)/.31f));
    halo*=saturate((1.f-x)/.48f);
    float3 light=rgb(0xff4328)*(.29f*halo*(1.f+.2f*u.activity.x+.25f*level)
                              +.16f*exp(-r/90.f)+.55f*exp(-r/(16.f+level*9.f)));
    light+=float3(1.f,.91f,.65f)*2.f*exp(-r/6.f);
    light+=float3(1.f,.45f,.14f)*(.36f+.48f*level)*exp(-r/(19.f+12.f*level));
    light*=1.f-.35f*u.activity.y+.22f*u.motion.y;
    return float4(sky+light,1.f);
}
struct Strand {
    float4 position [[position]];
    float4 tint;
    float2 stroke; // Signed distance to center and half-width, in drawable pixels.
};
float2 rotateNova(float2 p,float a) {
    return float2(p.x*cos(a)-p.y*sin(a),p.x*sin(a)+p.y*cos(a));
}
// Share the exact endpoints between the filaments and their glints.
float2 novaRay(float i, float seed, float radius, constant NovaUniforms &u) {
    float t=u.timing.x;
    float angle=i*2.399963f+.013f*sin(t*.46f+i)+.026f*sin(u.timing.y+i);
    float reach=min(164.f,radius*(.42f+.61f*seed+.05f*sin(t+i)+.28f*u.activity.z));
    return reach*float2(cos(angle),sin(angle));
}

// Project a sample across the fold as well as along its circumference.
float2 veilPoint(float angle, float b, float q, float ph, float radius,
                 float t, float think, float voice) {
    float v=b/M_PI_F;
    float tilt=.65f+.26f*sin(ph+2.f*q+b)+.24f*think;
    float drift=sin(2.f*angle+q-ph*1.4f+b);
    float rho=.88f+.115f*cos(b+.36f*sin(t+q))+.093f*sin(3.f*angle+q+ph+b*1.3f)
              +.051f*drift+.045f*voice*sin(5.f*angle+ph);
    float z=radius*(.16f*drift+.14f*sin(3.f*angle+ph+q-b)+.31f*(v-.5f));
    float2 xy=radius*rho*float2(cos(angle),sin(angle));
    float depth=xy.y*sin(tilt)+z*cos(tilt);
    xy.y=xy.y*cos(tilt)-z*sin(tilt);
    return rotateNova(xy,q+.48f*sin(ph+q)+b*.62f)*720.f/(720.f-depth);
}

constant float spokeAngles[11]={11,46,74,114,141,169,207,234,273,308,339};
vertex Strand strandVertex(uint id [[vertex_id]], uint instance [[instance_id]],
                           constant NovaUniforms &u [[buffer(0)]]) {
    float t=u.timing.x, listen=u.activity.x, think=u.activity.y, voice=u.activity.z;
    float radius=u.timing.z;
    uint lines=uint(u.activity.w);
    float f;
    float side=(id%2==0)?-1.f:1.f;
    float2 p;
    float3 color;
    float alpha;
    float scale=novaScale(u.viewport.xy);
    float2 stroke;
    if(instance<3*lines) {
        uint layer=instance/lines;
        float v=float(instance%lines)/float(lines-1);
        float b=v*M_PI_F, q=layer==0?.55f:layer==1?2.52f:4.44f;
        float ph=.45f*t+.2f*sin(.71f*t)+.30f*u.timing.y;
        float angle=float(id/2)*(2.f*M_PI_F/u.viewport.w);
        p=veilPoint(angle,b,q,ph,radius,t,think,voice);
        // Project the desktop gradient along the rotating axis of each layer.
        float along=dot(p,rotateNova(float2(1.f,0.f),ph*.31f+q));
        float h=saturate(.5f+.5f*along/radius);
        float blend=1.f-saturate(h/.38f)+saturate((h-.38f)/.36f)-saturate((h-.74f)/.26f);
        color=mix(rgb(ribbons[2*layer]),rgb(ribbons[2*layer+1]),blend);
        bool rim=v==0.f||v==1.f;
        float energy=layer==0?.148f:layer==1?.112f:.093f;
        alpha=rim?.34f:energy*(.62f+.58f*sin(b));
        // Match the soft footprint to local spacing. At folds, keep the
        // narrow highlights. Where the lines spread out, fill the gaps.
        float width=rim?.455f:.29f;
        float2 radial=normalize(p);
        float feather=.75f;
        if(!rim) {
            float2 next=veilPoint(angle,b+M_PI_F/float(lines-1),q,ph,radius,t,think,voice);
            float2 tangent=veilPoint(angle+.005f,b,q,ph,radius,t,think,voice)-p;
            float2 normal=normalize(float2(tangent.y,-tangent.x));
            float spacing=abs(dot(next-p,normal));
            float projection=max(.25f,abs(dot(normal,radial)));
            feather=max(1.f,spacing*scale*1.04f)/projection;
        }
        // Normalize to the same coverage ramp as the rays, preserving energy.
        stroke=float2(side*(width*scale+feather),width*scale)*(.75f/feather);
        p+=radial*side*(width+feather/scale);
    } else if(instance<3*lines+255) {
        float i=float(instance-3*lines);
        f=float(id/2)/16.f;
        float seed=hashNova(float2(i,7.f));
        float2 ray=novaRay(i,seed,radius,u);
        float width=(.19f+.43f*seed)*(1.f-f);
        stroke=float2(side*(width*scale+.75f),width*scale);
        p=f*ray+(stroke.x/scale)*normalize(float2(-ray.y,ray.x));
        color=mix(rgb(ribbons[0]),rgb(ribbons[1]),seed);
        float phase=fract(t*.21f+seed*8.f+.16f*u.timing.y);
        float spark=.12f+.75f*phase;
        float pulse=sin(M_PI_F*phase);
        float inward=listen*(1.f-smoothstep(0.f,.06f,abs(f-(1.f-spark))));
        float outward=(think+voice+.40f*u.motion.y)*(1.f-smoothstep(0.f,.06f,abs(f-spark)));
        alpha=(.16f+.33f*seed)*(1.f-f)*smoothstep(.01f,.16f,f)+pulse*pulse*pulse*(inward+outward);
    } else {
        // Eleven curved highlights, each with a central strand and four fine edges.
        uint index=instance-3*lines-255;
        uint spoke=index/5;
        float edge=float(index%5)-2.f;
        f=float(id/2)/16.f;
        float phase=float(spoke)*2.39996f;
        float beat=.5f+.5f*sin(1.38f*t+phase+.57f*sin(.63f*t+phase));
        float angle=spokeAngles[spoke]*M_PI_F/180.f+.045f*sin(.54f*t)+.12f*sin(u.timing.y)
                   +(.035f+.044f*think)*sin(t*.72f+phase);
        float reach=radius*(.65f+.14f*cos(phase*1.8f)+.22f*beat+.22f*voice-.29f*listen-.27f*think+.10f*u.motion.y);
        float bend=.033f*sin(phase+t*.72f+u.timing.y)*reach;
        float offset=edge*(1.55f+.58f*sin(.91f*t+phase+edge*.3f));
        float g=1.f-f;
        float y=3.f*g*g*f*offset*.58f+3.f*g*f*f*(bend+offset*1.8f)+f*f*f*(offset*.35f+bend*.55f);
        float width=edge==0.f?.485f:abs(edge)==1.f?.32f:.215f;
        stroke=float2(side*(width*scale+.75f),width*scale);
        p=rotateNova(float2(f*reach,y+stroke.x/scale),angle);
        color=mix(float3(1.f,.98f,.88f),rgb(ribbons[1]),smoothstep(0.f,.65f,f));
        alpha=(1.f-.58f*listen-.65f*think)*(.68f+.29f*beat+.18f*voice+.16f*u.motion.y)*(edge==0.f?1.f:.52f/abs(edge))*(1.f-smoothstep(.22f,1.f,f));
    }
    // The veils fold into a rotating spindle while Nova prepares a reply.
    if(instance<3*lines) {
        p.y*=1.f-.32f*think;
        p=rotateNova(p,u.timing.y);
    }
    float2 clip=float2(0.f,1.f-2.f*u.motion.x)+p*novaScale(u.viewport.xy)/u.viewport.xy*float2(2.f,-2.f);
    Strand outVertex;
    outVertex.stroke=stroke;
    outVertex.position=float4(clip,0.f,1.f);
    outVertex.tint=float4(color,saturate(alpha*(1.f+.2f*listen+.25f*voice)));
    return outVertex;
}
fragment float4 strandFragment(Strand v [[stage_in]]) {
    // Integrate both edges so even a subpixel tip fades to zero as it narrows.
    float d=abs(v.stroke.x), w=v.stroke.y;
    float coverage=smoothstep(-.75f,.75f,w-d)-smoothstep(-.75f,.75f,-w-d);
    return float4(v.tint.rgb,v.tint.a*coverage);
}

// Desktop-style dust and ray tips, rendered in one additive point draw.
struct Spark {
    float4 position [[position]];
    float size [[point_size]];
    float4 tint;
    float glow;
};

vertex Spark sparkVertex(uint id [[vertex_id]], constant NovaUniforms &u [[buffer(0)]]) {
    float t=u.timing.x, radius=u.timing.z;
    float i=float(id);
    float phase=hashNova(float2(i,41.f));
    float sizeSeed=hashNova(float2(i,13.f));
    float3 color=rgb(phase>.36f?0xff8b67:0xffb553);
    float2 p;
    float diameter, alpha, glow;
    if(id<255) {
        float seed=hashNova(float2(i,7.f));
        p=novaRay(i,seed,radius,u);
        float pulse=.5f+.5f*sin(1.87f*t+phase*2.f*M_PI_F);
        pulse=pulse*pulse*pulse;
        diameter=.78f+sizeSeed+1.04f*pulse;
        alpha=seed>.31f ? .12f+.64f*pulse : 0.f;
        glow=seed>.65f ? .56f*smoothstep(.55f,1.f,pulse) : 0.f;
        color=mix(color,float3(1.f),.38f*pulse);
    } else {
        float listen=u.activity.x, think=u.activity.y, speak=u.motion.y;
        float d=fract(hashNova(float2(i,23.f))+u.motion.z);
        float angle=hashNova(float2(i,31.f))*2.f*M_PI_F+u.motion.w*(.3f+phase);
        float distance=mix(.22f+1.10f*d,1.04f+.13f*d,think);
        p=radius*distance*float2(cos(angle),sin(angle));
        float activity=listen+speak+think;
        diameter=.6f+1.35f*sizeSeed+.65f*activity;
        float flicker=.28f+.28f*sin(t*1.2f+43.f*phase);
        alpha=(flicker+.27f*activity)*(1.f-d)*smoothstep(0.f,.08f,d);
        glow=.45f*activity;
    }
    float scale=novaScale(u.viewport.xy);
    float2 clip=float2(0.f,1.f-2.f*u.motion.x)+p*scale/u.viewport.xy*float2(2.f,-2.f);
    Spark v;
    v.position=float4(clip,0.f,1.f);
    v.size=max(2.f,diameter*scale*4.f);
    v.tint=float4(color,saturate(alpha*(1.f+.2f*u.activity.x+.25f*u.activity.z)));
    v.glow=glow;
    return v;
}

fragment float4 sparkFragment(Spark v [[stage_in]], float2 uv [[point_coord]]) {
    float r=length(uv-.5f)*8.f;
    float core=1.f-smoothstep(.55f,1.35f,r);
    float halo=v.glow*exp(-.34f*r*r);
    return float4(v.tint.rgb,v.tint.a*saturate(core+halo));
}
