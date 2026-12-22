struct Camera { eye:vec4f, right:vec4f, up:vec4f, forward:vec4f }
struct Track { center:vec4f, abcd:vec4f, ef:vec4f }
@group(0) @binding(0) var<uniform> cam:Camera;
@group(0) @binding(1) var<storage,read> tracks:array<Track>;

fn lower(t:Track)->mat3x3f {
  return mat3x3f(t.abcd.xyz,vec3f(0,t.abcd.w,t.ef.x),vec3f(0,0,t.ef.y));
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

// Lines are screen-space quads, one instance per segment, so they have a width and soft edges.
// size is the canvas in device pixels, width the half width of a line in device pixels, and
// grid.xyz with grid.w the centre of the ground grid and the radius it fades out at.
struct View { size:vec2f, width:f32, pad:f32, grid:vec4f }
@group(0) @binding(4) var<uniform> view:View;
struct Line {
  @builtin(position) pos:vec4f,
  @location(0) color:vec4f,
  @location(1) world:vec3f,
  @location(2) @interpolate(linear) side:f32,
  @location(3) @interpolate(flat) half:f32
}
// Alpha carries two flags: below 0 the line belongs to the grid and fades with distance, above 1 it is drawn
// twice as wide with alpha - 1.
@vertex fn grid(@builtin(vertex_index) i:u32,@location(0) a:vec3f,@location(1) ca:vec4f,
    @location(2) b:vec3f,@location(3) cb:vec4f)->Line {
  let near=max(0.2,cam.forward.w*0.002);
  let da=dot(a-cam.eye.xyz,cam.forward.xyz);
  let db=dot(b-cam.eye.xyz,cam.forward.xyz);
  if(da<near && db<near) { return Line(vec4f(0,0,-1,1),vec4f(0),a,0,1); }
  // Cut the part behind the camera, which has no screen direction.
  var p=a;
  var q=b;
  if(da<near) { p=mix(a,b,(near-da)/(db-da)); }
  if(db<near) { q=mix(b,a,(near-db)/(da-db)); }
  let P=project(p);
  let Q=project(q);
  let along=(Q.xy/Q.w-P.xy/P.w)*view.size;
  let normal=vec2f(-along.y,along.x)/max(length(along),1e-6);
  let end=i>1u;
  let side=select(-1.,1.,(i&1u)==1u);
  let color=select(ca,cb,end);
  let half=view.width*select(1.,2.,color.a>1.)+1.;
  var pos=select(P,Q,end);
  pos=vec4f(pos.xy+normal*side*half*2./view.size*pos.w,pos.zw);
  return Line(pos,color,select(p,q,end),side*half,half);
}
@fragment fn ink(l:Line)->@location(0) vec4f {
  var a=select(l.color.a,l.color.a-1.,l.color.a>1.);
  if(l.color.a<0.) { a=-l.color.a*(1.-smoothstep(0.3,1.,distance(l.world.xy,view.grid.xy)/view.grid.w)); }
  return vec4f(l.color.rgb,a*clamp(l.half-abs(l.side),0.,1.));
}
// Backdrop: a quiet gradient, lighter towards the sky, so depth reads without competing with the data.
@fragment fn backdrop(@builtin(position) pos:vec4f)->@location(0) vec4f {
  let p=pos.xy/view.size-0.5;
  let sky=cam.up.z*-p.y+cam.forward.z*0.5;
  let c=mix(vec3f(0.027,0.063,0.1),vec3f(0.06,0.13,0.19),smoothstep(-0.35,0.75,sky));
  return vec4f(c*(1.-0.45*dot(p,p)),1.);
}

struct Out {
  @builtin(position) pos:vec4f,
  @location(0) world:vec3f,
  @location(1) @interpolate(flat) id:u32
}
@vertex fn cube(@builtin(vertex_index) i:u32,@builtin(instance_index) id:u32)->Out {
  let t=tracks[id];
  let L=lower(t);
  let k=array<u32,14>(0,1,2,3,7,1,5,0,4,2,6,7,4,5)[i];
  let corner=vec3f(f32(k&1u),f32((k>>1u)&1u),f32(k>>2u))-0.5;
  let p=t.center.xyz+L*(6.0*corner);
  return Out(project(p),p,id);
}

// Abramowitz & Stegun 7.1.27, maximum absolute error 5e-4: under a tenth of an 8-bit colour step.
fn erf(x:f32)->f32 {
  let a=abs(x);
  let p=1.+a*(0.278393+a*(0.230389+a*(0.000972+a*0.078108)));
  let q=p*p;
  return sign(x)*(1.-1./(q*q));
}
// Colour and alpha of one volume at this pixel, shared by the sorted and the order-independent path.
// Everything is measured in the volume's own standard deviations, so the size, shape and position on screen
// are the covariance's and a 3 m volume is as solid as a 300 m one. Light only adds shading.
// center.w holds the alert (1) and coasting (2) flags, plus 4 for the selected track.
fn shade(in:Out)->vec4f {
  let t=tracks[in.id];
  let L=lower(t);
  let o=whiten(L,cam.eye.xyz-t.center.xyz);
  let ray=normalize(in.world-cam.eye.xyz);
  let v=whiten(L,ray);
  let dir=v/length(v);
  let mid=-dot(o,dir);
  let nearest=o+mid*dir;
  let r=length(nearest);
  let h=sqrt(max(0.,9.-r*r));
  let lo=max(-h,-mid);
  let width=max(0.0005,fwidth(r));
  // Where the ray meets the 2 sigma surface, as a unit vector in whitened space.
  let hit=(nearest-sqrt(max(0.,4.-r*r))*dir)*0.5;
  let lines=abs(hit)/max(fwidth(hit),vec3f(0.0005));
  if(r>=3. || h<=lo){ discard; }
  // Probability along the ray: 1 at the centre, 0.13 at 2 sigma, 0.01 at 3 sigma.
  let mass=0.5*exp(-0.5*r*r)*(erf(h*0.70710678)-erf(lo*0.70710678));
  let flags=u32(t.center.w);
  let alert=(flags&3u)==1u;
  let coast=(flags&2u)!=0u;
  let chosen=(flags&4u)!=0u;
  var lit=0.;
  var rim=0.;
  if(r<2.) {
    // The world normal of an ellipsoid is inverse(transpose(L)) times the whitened one.
    let nz=hit.z/L[2].z;
    let ny=(hit.y-L[1].z*nz)/L[1].y;
    let n=normalize(vec3f((hit.x-L[0].y*ny-L[0].z*nz)/L[0].x,ny,nz));
    // A soft light from above and to the left of the viewer.
    lit=0.5+0.5*dot(n,cam.up.xyz*0.766-cam.right.xyz*0.478-cam.forward.xyz*0.431);
    let facing=1.-abs(dot(n,ray));
    rim=facing*facing*facing;
  }
  let inner=1.-smoothstep(1.-width,1.+width,r);
  let outer=1.-smoothstep(2.-width,2.+width,r);
  let edge1=1.-smoothstep(0.4,1.5,abs(r-1.)/width);
  let edge2=1.-smoothstep(0.5,1.8,abs(r-2.)/width);
  // Three great circles on the near side show how the volume is turned.
  let frame=outer*(1.-smoothstep(0.2,1.2,min(lines.x,min(lines.y,lines.z))));
  var tint=vec3f(0.05,0.5,0.72);
  var bright=vec3f(0.62,1.,0.97);
  var solid=0.;
  if(alert) {
    // Alerts change pattern as well as colour: bands across the shell, and a slow pulse.
    let pulse=0.75+0.25*sin(cam.eye.w*4.);
    tint=vec3f(0.86,0.25,0.03);
    bright=vec3f(1.,0.83,0.42);
    solid=outer*(0.16+0.3*step(0.5,fract(hit.z*3.+0.25)))*pulse;
  }
  if(coast) { tint=vec3f(0.27,0.36,0.46); bright=vec3f(0.72,0.82,0.92); }
  let glow=mass*0.62;
  let shell=outer*(0.1+0.45*rim);
  let core=inner*0.26;
  let line=max(edge1*0.75,max(edge2,frame*0.38));
  var alpha=1.-(1.-glow)*(1.-shell)*(1.-core)*(1.-solid);
  alpha=max(alpha,line*0.95)*select(0.82,1.,chosen||alert)*select(1.,0.62,coast);
  let body=mix(tint,bright,clamp(0.1+0.34*mass+0.5*outer*lit*lit+0.35*rim*outer,0.,1.));
  return vec4f(mix(body,bright,line),min(alpha,0.94));
}
// Sorted path: blend each volume over the scene, back to front.
@fragment fn gaussian(in:Out)->@location(0) vec4f { return shade(in); }

// Weighted blended order-independent transparency (McGuire and Bavoil, 2013).
// accum sums weight * premultiplied colour and weight * alpha. reveal multiplies (1 - alpha).
struct Layers { @location(0) accum:vec4f, @location(1) reveal:f32 }
@fragment fn gaussianOit(in:Out)->Layers {
  let c=shade(in);
  // cam.forward.w holds the distance to the focus, so nearer volumes weigh more at any zoom.
  let depth=1./in.pos.w/max(cam.forward.w,1.);
  let weight=clamp(1./(0.001+pow(depth,4.)),0.01,100.);
  return Layers(vec4f(c.rgb*c.a,c.a)*weight,c.a);
}

@group(0) @binding(2) var accumLayer:texture_2d<f32>;
@group(0) @binding(3) var revealLayer:texture_2d<f32>;
@vertex fn fullscreen(@builtin(vertex_index) i:u32)->@builtin(position) vec4f {
  let p=array<vec2f,3>(vec2f(-1,-1),vec2f(3,-1),vec2f(-1,3))[i];
  return vec4f(p,0,1);
}
@fragment fn composite(@builtin(position) pos:vec4f)->@location(0) vec4f {
  let px=vec2i(pos.xy);
  let accum=textureLoad(accumLayer,px,0);
  if(accum.a<1e-5){ discard; }
  return vec4f(accum.rgb/accum.a,1.-textureLoad(revealLayer,px,0).r);
}
