struct Camera { eye:vec4f, right:vec4f, up:vec4f, forward:vec4f }
struct Track { center:vec4f, abcd:vec4f, ef:vec4f }
@group(0) @binding(0) var<uniform> cam:Camera;
@group(0) @binding(1) var<storage,read> tracks:array<Track>;

fn factor(v:vec4f,w:vec2f)->mat3x3f {
  let a=sqrt(v.x);
  let b=v.y/a;
  let c=v.z/a;
  let d=sqrt(v.w-b*b);
  let e=(w.x-b*c)/d;
  let f=sqrt(w.y-c*c-e*e);
  return mat3x3f(vec3f(a,b,c),vec3f(0,d,e),vec3f(0,0,f));
}

// Forward substitution evaluates inverse(L) * v.
fn whiten(L:mat3x3f,v:vec3f)->vec3f {
  let x=v.x/L[0].x;
  let y=(v.y-L[0].y*x)/L[1].y;
  return vec3f(x,y,(v.z-L[0].z*x-L[1].z*y)/L[2].z);
}

fn project(p:vec3f)->vec4f {
  let v=p-cam.eye.xyz;
  let z=dot(v,cam.forward.xyz);
  return vec4f(dot(v,cam.right.xyz)*cam.right.w,dot(v,cam.up.xyz)*cam.up.w,z-0.1,z);
}
struct Line { @builtin(position) pos:vec4f, @location(0) color:vec4f }
@vertex fn grid(@location(0) p:vec3f,@location(1) color:vec4f)->Line {
  return Line(project(p),color);
}
@fragment fn ink(l:Line)->@location(0) vec4f { return l.color; }

struct Out {
  @builtin(position) pos:vec4f,
  @location(0) world:vec3f,
  @location(1) @interpolate(flat) id:u32
}
@vertex fn cube(@builtin(vertex_index) i:u32,@builtin(instance_index) id:u32)->Out {
  let t=tracks[id];
  let L=factor(t.abcd,t.ef.xy);
  let k=array<u32,14>(0,1,2,3,7,1,5,0,4,2,6,7,4,5)[i];
  let corner=vec3f(f32(k&1u),f32((k>>1u)&1u),f32(k>>2u))-0.5;
  let p=t.center.xyz+L*(6.0*corner);
  return Out(project(p),p,id);
}

// Abramowitz & Stegun 7.1.26, maximum absolute error 1.5e-7.
fn erf(x:f32)->f32 {
  let t=1.0/(1.0+0.3275911*abs(x));
  let poly=(((((1.061405429*t-1.453152027)*t)+1.421413741)*t-0.284496736)*t+0.254829592)*t;
  return sign(x)*(1.0-poly*exp(-x*x));
}
fn chordIntegral(r:f32,lo:f32,hi:f32,speed:f32)->f32 {
  return 1.25331414*exp(-0.5*r*r)*(erf(hi*0.70710678)-erf(lo*0.70710678))/speed;
}
@fragment fn gaussian(in:Out)->@location(0) vec4f {
  let t=tracks[in.id];
  let L=factor(t.abcd,t.ef.xy);
  let o=whiten(L,cam.eye.xyz-t.center.xyz);
  let v=whiten(L,normalize(in.world-cam.eye.xyz));
  let speed=length(v);
  let dir=v/speed;
  let mid=-dot(o,dir);
  let nearest=o+mid*dir;
  let r=length(nearest);
  let h=sqrt(max(0.,9.-r*r));
  let lo=max(-h,-mid);
  let width=max(0.001,fwidth(r));
  let hit=nearest-h*dir;
  let bands=abs(fract(hit*0.82+0.5)-0.5)/max(fwidth(hit*0.82),vec3f(0.001));
  if(r>=3. || h<=lo){ discard; }
  let integral=chordIntegral(r,lo,h,speed);
  let density=1.-exp(-integral/95.);
  let ring=1.-smoothstep(0.12,1.05,min(abs(r-1.),abs(r-2.))/width);
  // Screen-facing azimuth keeps the dashes distinct at shallow camera angles.
  let offset=L*nearest;
  let angle=atan2(dot(offset,cam.up.xyz),dot(offset,cam.right.xyz)+0.000001);
  let dash=step(0.36,fract(angle*3.82));
  let pulse=0.7+0.3*sin(cam.eye.w*5.);
  let rim=1.-smoothstep(0.25,1.5,abs(r-2.78)/width);
  let wire=1.-smoothstep(0.1,0.85,min(bands.x,min(bands.y,bands.z)));
  let warning=t.center.w>0.;
  let shell=select(0.,pulse*max(wire*dash,rim*(0.25+0.75*dash)),warning);
  let tint=select(vec3f(0.09,0.73,1.),vec3f(1.,0.49,0.07),warning);
  let bright=select(vec3f(0.68,1.,1.),vec3f(1.,0.94,0.62),warning);
  return vec4f(mix(tint,bright,max(shell,max(ring*0.8,density*density))),min(1.,density+ring*0.56+shell));
}
