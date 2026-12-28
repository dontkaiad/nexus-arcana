"""The stickers of core/faces out of the drawings of the Mini App: a pose, a face on it, a white edge.

Run by hand after the art changes: python scripts/make_faces.py (needs Pillow).
"""
import os
import re
from pathlib import Path

from PIL import Image, ImageFilter
ROOT = Path(__file__).resolve().parent.parent
R = f"{ROOT}/miniapp/frontend/src/twins/art/"; OUT = f"{ROOT}/core/faces"
def meta(who):
    s=open(R+who+'.js').read()
    P={k:list(map(int,v.split(','))) for k,v in re.findall(r"^  (\w+): \[([\d, ]+)\],$",s,re.M)}
    Q={k:(list(map(int,a.split(','))),list(map(int,b.split(',')))) for k,a,b in re.findall(r"^  (\w+): \[\[([\d, ]+)\], \[([\d, ]+)\]\],$",s,re.M)}
    return P,Q
SET={'nexus':{'hello':('wave',[]),'yay':('up',['f_yay']),'joy':('base',['f_bliss']),'wow':('talk1',['f_wow']),'guilty':('scratch',['f_guilty']),'sly':('point',['f_sly']),'sleepy':('yawn',[]),'rest':('back',['f_bliss'])},
 'arcana':{'hello':('wave',[]),'joy':('base',['f_laugh']),'sly':('fold',['f_irony']),'roll':('fold',['f_roll']),'care':('base',['f_care']),'hush':('hush',[]),'sleepy':('yawn',[]),'cards':('cards',[])}}
for who,m in SET.items():
    P,Q=meta(who); sheet=Image.open(R+who+'/parts.webp').convert('RGBA'); os.makedirs(f'{OUT}/{who}',exist_ok=True)
    def lay(c,k):
        if k in Q:
            (x,y,w,h),(sx,sy)=Q[k]; im=sheet.crop((sx,sy,sx+w,sy+h))
        else:
            x,y,w,h=P[k]; im=Image.open(f'{R}{who}/{k}.webp').convert('RGBA')
            if im.size!=(w,h): im=im.resize((w,h),Image.LANCZOS)
        L=Image.new('RGBA',c.size); L.paste(im,(x,y)); return Image.alpha_composite(c,L)
    for name,(pose,parts) in m.items():
        c=Image.new('RGBA',(1024,1536))
        c=lay(c,'cloud')
        c=lay(c,pose)
        if pose=='wave' : c=lay(c,'waveA')
        for p in parts: c=lay(c,p)
        d='drape' if (who=='nexus' and pose=='base') else 'd_'+pose
        if d in P or d in Q: c=lay(c,d)
        c=c.crop((0,60,1024,860)); b=c.getbbox(); c=c.crop(b)
        k=min(484/c.width,484/c.height); c=c.resize((round(c.width*k),round(c.height*k)),Image.LANCZOS)
        S=Image.new('RGBA',(512,512)); S.paste(c,((512-c.width)//2,(512-c.height)//2))
        a=S.getchannel('A').point(lambda v:255 if v>60 else 0).resize((1024,1024)).filter(ImageFilter.MaxFilter(23)).filter(ImageFilter.GaussianBlur(3)).resize((512,512),Image.LANCZOS)
        W=Image.new('RGBA',(512,512),(255,255,255,0)); W.putalpha(a); W=Image.alpha_composite(W,S)
        W.save(f'{OUT}/{who}/{name}.webp',quality=86,method=6)
