import numpy as np,cv2
from PIL import Image
for n in ['3712','3490','3845','3644','3714','3709','8664','5084','5085']:
    a=np.asarray(Image.open(f'cut_{n}.png')).copy();m=a[...,3].astype(np.float32)/255
    m=np.clip((m-.35)/.5,0,1)
    k,l,st,_=cv2.connectedComponentsWithStats((m>.3).astype(np.uint8))
    big=1+st[1:,4].argmax();keep=cv2.dilate((l==big).astype(np.uint8),np.ones((5,5)));m*=keep
    # drop thin floor lines
    op=cv2.morphologyEx((m>.3).astype(np.uint8),cv2.MORPH_OPEN,np.ones((13,13)));m*=cv2.dilate(op,np.ones((17,17)))
    rgb=a[...,:3].astype(np.float32)
    g={'8664':(1.0,1.04,1.32,1.05),'5085':(1.02,1.0,.98,1.35),'3644':(1,1,1.02,1.12),'3709':(1,1,1.05,1.12),'3714':(1,1,1.03,1.1)}.get(n,(1,1,1,1.05))
    rgb=255*np.clip(rgb/255*np.array(g[:3]),0,1)**(1/g[3])
    o=np.dstack([rgb,m*255]).clip(0,255).astype(np.uint8);ys,xs=np.where(m>.1)
    im=Image.fromarray(o[ys.min():ys.max()+1,xs.min():xs.max()+1]);print(n,im.size);im.thumbnail((900,900));im.save(f'd{n}.png')
