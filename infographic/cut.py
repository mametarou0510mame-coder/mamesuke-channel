import glob,numpy as np,onnxruntime as ort,cv2
from PIL import Image,ImageOps
s=ort.InferenceSession('isnet.onnx');inp=s.get_inputs()[0].name
# name: crop fractions x0,y0,x1,y1
C={'3712':(0,.24,1,1),'3490':(.1,.18,.95,.92),'3845':(.2,.28,.8,.85),'3846':(.15,.35,.75,.85),'3644':(.15,.22,.75,1),'3752':(0,.2,1,1),
'5084':(.05,.05,.85,.95),'5087_2':(0,.25,1,.78),'8664':(.3,.27,.75,.92),'5155':(.35,.35,.78,.94),'8702':(.2,.58,.75,.86),'3842':(0,.2,.9,.9),
'3709':(0,0,1,1),'3539':(.15,.3,1,1),'3714':(.1,.25,1,1),'3839':(.15,.35,.9,1),'8706':(.38,.45,.98,.68),'8708':(.25,.35,.8,.98),'3849':(.1,.4,.85,1),'5085':(.22,.08,.82,.42)}
import sys
for n,c in C.items():
    f=glob.glob(f'/mnt/user-data/uploads/*IMG_{n}.jpeg')[0]
    im=ImageOps.exif_transpose(Image.open(f)).convert('RGB');W,H=im.size
    im=im.crop((int(c[0]*W),int(c[1]*H),int(c[2]*W),int(c[3]*H)));im.thumbnail((1400,1400));a=np.asarray(im)
    x=cv2.resize(a,(1024,1024)).astype(np.float32)/max(a.max(),1)-.5
    m=s.run(None,{inp:x.transpose(2,0,1)[None]})[0][0,0];m=(m-m.min())/(m.max()-m.min())
    m=cv2.resize(m,im.size,interpolation=cv2.INTER_CUBIC).clip(0,1)
    Image.fromarray(np.dstack([a,(m*255).astype(np.uint8)])).save(f'cut_{n}.png',compress_level=1)
S=Image.new('RGB',(5*400,4*400),(255,120,160))
for i,n in enumerate(C):
    p=Image.open(f'cut_{n}.png');p.thumbnail((390,390));S.paste(p,((i%5)*400,(i//5)*400),p)
S.save('cuts.jpg')
