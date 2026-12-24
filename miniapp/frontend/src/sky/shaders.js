// Shaders of the living sky, taken from src/_design_refs/living-sky.html; fog (`fg`) is the only addition.
/* eslint-disable */
import { SHORE } from './shore.js'

export const VERTEX = 'attribute vec2 v;void main(){gl_Position=vec4(v,0.,1.);}'

// the moon is drawn once into a texture
export const MOON = `precision highp float;uniform vec2 R;
float h(vec2 v){v=fract(v*vec2(123.34,456.21));v+=dot(v,v+45.32);return fract(v.x*v.y);}
float ns(vec2 v){vec2 i=floor(v),f=fract(v);f=f*f*(3.-2.*f);return mix(mix(h(i),h(i+vec2(1,0)),f.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),f.x),f.y);}
float fb(vec2 v){float s=0.,a=.5;for(int i=0;i<5;i++){s+=a*ns(v);v=v*2.03+vec2(7.1,3.7);a*=.5;}return s;}
float cr(vec2 v){vec2 i=floor(v),f=fract(v);float s=0.;for(int y=-1;y<=1;y++)for(int x=-1;x<=1;x++){vec2 g=vec2(x,y);vec2 o=vec2(h(i+g),h(i+g+9.7))*.7+.15;float r=.14+.3*h(i+g+3.3);float d=length(g+o-f)/r;s+=smoothstep(1.25,1.,d)*smoothstep(.55,1.,d)*.6-smoothstep(1.,.25,d)*.5;}return s;}
void main(){vec2 q=(gl_FragCoord.xy/R-.5)/.49;float z=sqrt(max(0.,1.-dot(q,q)));vec3 n=vec3(q,z);vec2 m=q/(.55+z*.6)*1.25;
float e=.012;float b0=cr(m*2.3)+cr(m*5.2+4.)*.45+fb(m*7.)*.35,bx=cr((m+vec2(e,0))*2.3)+cr((m+vec2(e,0))*5.2+4.)*.45+fb((m+vec2(e,0))*7.)*.35,by=cr((m+vec2(0,e))*2.3)+cr((m+vec2(0,e))*5.2+4.)*.45+fb((m+vec2(0,e))*7.)*.35;
n=normalize(n-vec3(bx-b0,by-b0,0.)*.9);float l=clamp(dot(n,normalize(vec3(-.3,.26,.92))),0.,1.);
float mar=smoothstep(.38,.62,fb(m*1.35+2.4));vec3 al=mix(vec3(1.,.97,.9),vec3(.62,.6,.7),mar*.75)*(.86+.24*fb(m*11.));
gl_FragColor=vec4(al*(pow(l,.8)*1.12+.05)/1.5,l);}`

export const SKY = `precision highp float;uniform vec2 R;uniform float T,p,fg;uniform vec3 sn,mn,wx;uniform vec3 D[9];uniform vec3 N[9];
uniform sampler2D Nz,Mt;
float h(vec2 v){v=fract(v*vec2(.12334,.45621));v+=dot(v,v+45.32);return fract(v.x*v.y*97.3);}
float ns(vec2 v){vec2 i=floor(v),f=fract(v);f=f*f*(3.-2.*f);return texture2D(Nz,(i+f+.5)/256.).r;}
float fb(vec2 v){float s=0.,a=.5;for(int i=0;i<4;i++){s+=a*ns(v);v=v*2.03+vec2(7.1,3.7);a*=.5;}return s+.03;}
vec3 ramp(float t,vec3 a,vec3 b,vec3 c,vec3 d){return t<.22?mix(a,b,t/.22):t<.58?mix(b,c,(t-.22)/.36):mix(c,d,(t-.58)/.42);}
void main(){vec2 u=gl_FragCoord.xy/R;float a=R.x/R.y,H=a<${SHORE.tallBelow}?${SHORE.tall}:${SHORE.wide};vec2 P=vec2(u.x*a,u.y);vec2 P0=P;bool wt=P.y<H;float dep=0.;
if(wt){dep=(H-P.y)/H;P.y=H+(H-P.y)*2.1;float w=ns(vec2(P.x*9.,u.y*150.-T*.9))-.5;P.x+=w*.05*(.4+dep*2.);P.y+=w*.05*dep;}
float t=clamp((P.y-H)/(1.-H),0.,1.);
float day=1.-smoothstep(.04,.46,p),nt=smoothstep(.5,.95,p),dk=clamp(1.-day-nt,0.,1.);
vec3 c=ramp(t,D[0],D[1],D[2],D[3])*day
+ramp(t,vec3(1.,.6,.3),vec3(.93,.4,.42),vec3(.42,.24,.5),vec3(.05,.22,.31))*dk
+ramp(t,N[0],N[1],N[2],N[3])*nt;
float ds=distance(P,sn.xy),dm=distance(P,mn.xy);
vec3 sc=mix(D[8],vec3(1.,.46,.2),smoothstep(0.,.45,p));
float so=1.-smoothstep(.47,.56,p);
float cl=fb(vec2(P.x*1.7+T*.012,P.y*4.6-T*.004)+fb(P*2.2+T*.01)*.9);
float cm=smoothstep(.5-.24*wx.x,.86-.16*wx.x,cl)*(1.-smoothstep(.55,1.,t)*.55);
float st=0.;if(nt>.01&&t>0.)for(int k=0;k<2;k++){vec2 g=P*(48.+float(k)*46.);vec2 i=floor(g),f=fract(g)-.5;float r=h(i+float(k)*31.);vec2 o=(vec2(h(i+1.7),h(i+5.1))-.5)*.6;st+=step(.86,r)*smoothstep(.11,0.,length(f-o))*(.45+.55*sin(T*(1.+r*3.)+r*90.))*(.4+r*.6);}
c+=mix(N[8],vec3(1.),.4)*st*.8*nt*(1.-cm*.9)*smoothstep(.02,.3,t);
c=mix(c,sc*vec3(1.05,1.02,1.),so*clamp(exp(-ds*4.6)*.62+exp(-max(ds-sn.z,0.)*20.)*.6,0.,.96));
float ang=abs(atan(P.x-sn.x,P.y-sn.y))+.35*sin((P.x-sn.x)*3.);c+=vec3(1.,.8,.45)*so*day*exp(-ds*3.)*.2*pow(ns(vec2(ang*8.,T*.12)),2.);
c+=N[8]*N[8]*smoothstep(.4,.8,p)*(exp(-max(dm-mn.z,0.)*10.)*.6+exp(-max(dm-mn.z,0.)*2.4)*.13);
float sz=sqrt(max(0.,1.-pow(min(ds/sn.z,1.),2.)));vec3 sd=mix(sc*vec3(1.,.86,.62),mix(sc,vec3(1.,.97,.84),.72),pow(sz,.7));sd*=.95+.1*fb((P-sn.xy)/sn.z*2.6+T*.04);c=mix(c,sd,so*(1.-smoothstep(sn.z-2.2/R.y,sn.z,ds)));
if(p>.4&&dm<mn.z*1.02){vec2 q=(P-mn.xy)/mn.z;vec4 mm=texture2D(Mt,q*.49+.5);vec3 mo=mm.rgb*1.5;mo=mix(mo*N[8]*1.12,N[2]*1.3,.2*(1.-mm.a)+.1);c=mix(c,mo,1.-smoothstep(1.-2./(R.y*mn.z),1.,length(q)));}
vec3 cc=day*D[7]+dk*vec3(1.,.62,.5)+nt*N[7];
c=mix(c,cc+sc*so*exp(-ds*3.)*.3+N[8]*.5*nt*exp(-dm*4.)*.6,cm*(.62*day+.6*dk+.42*nt));
if(wx.x>.01&&!wt){vec2 lp=mix(sn.xy,mn.xy,smoothstep(.45,.55,p));vec2 v=vec2(P.x*3.1-T*.022,P.y*6.2);float w=fb(v*.8+4.)*.7;float d=fb(v+w)+.16*smoothstep(.45,.95,P.y)-.04;float ld=distance(lp,P);vec2 L=(lp-P)/(ld+.12)*vec2(.17,.32);float d2=fb(v+w+L)+.16*smoothstep(.45,.95,P.y)-.04;
float cv=smoothstep(.5,.66,d)*smoothstep(.1,.45,t)*wx.x*(1.-.72*exp(-pow(ld*7.5,2.)));float li=clamp(.55+(d-d2)*3.2,0.,1.);vec3 hi=day*mix(D[7],D[2],.42)*.93+dk*vec3(1.,.72,.58)+nt*mix(N[7]*1.5,N[8]*.62,.55),lo=day*mix(D[2],D[7],.12)*.74+dk*vec3(.42,.28,.4)+nt*N[7]*.55;
c=mix(c,mix(lo,hi,li)+D[8]*so*exp(-ds*5.)*.18,cv*.93);}
if(P.y<H+.16){float l1=.035+.075*fb(vec2(P.x*2.1+3.,1.))+.018*ns(vec2(P.x*13.,2.)),l2=.012+.05*fb(vec2(P.x*3.3+9.,4.))+.012*ns(vec2(P.x*26.,7.));
vec3 k1=day*D[4]+dk*vec3(.44,.26,.4)+nt*N[4],k2=day*D[5]+dk*vec3(.18,.14,.27)+nt*N[5];
float y=P.y-H;c=mix(c,mix(k1,c,.28),smoothstep(l1+.002,l1-.002,y));c=mix(c,k2,smoothstep(l2+.002,l2-.002,y));
}
if(wt){c=mix(c,day*D[6]+dk*vec3(.18,.16,.3)+nt*N[6],.22+dep*.42);
float gx=abs(P.x-(p<.52?sn.x:mn.x));float gl=smoothstep(.56,.9,ns(vec2(P.x*30.,u.y*420.-T*1.6)))*1.3*exp(-gx*(9.-dep*4.));c+=(p<.52?sc:N[8])*gl*.75*(p<.52?so:smoothstep(.6,.9,p));}
if(fg>.01){float fn=fb(vec2(P0.x*1.4+T*.016,P0.y*3.4))*.7+fb(vec2(P0.x*3.1-T*.01,P0.y*7.))*.3;
vec3 fc=day*mix(D[7],vec3(.76,.79,.8),.55)+dk*vec3(.62,.46,.5)+nt*mix(N[7],vec3(.34,.37,.48),.6);
float fm=clamp(.5+.8*(fn-.35)+.35*(1.-smoothstep(.1,.75,u.y)),0.,.95)*(1.-.5*smoothstep(.72,.92,u.y));
c=mix(c,fc,fg*fm);}
c=mix(c,vec3(dot(c,vec3(.33))),wx.x*.08);
c+=(h(gl_FragCoord.xy+fract(T))-.5)*.018;gl_FragColor=vec4(c,1.);}`
