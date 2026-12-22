"""lama_fp32.onnx made lean: python tools/lean_lama.py local/models/lama_fp32.onnx local/models/lama_lean.onnx (needs onnx, onnxruntime).
Local addition (Film-scanner, 2026-12-22), not upstream.

The same numbers with the batch fixed to one and every Fourier transform written as plain matrix products on the last two axes: no
transposes, no five-dimensional tensors, nothing worked out anew at every run. It loads in a second instead of 16, runs a fifth sooner
on the processor, and DirectML takes it (it refuses the original): 0.22 s a piece on a Radeon 890M against 1.6 s."""
import sys,time,collections,re,os,numpy as np,onnx,onnxruntime as o
from onnx import helper as H, numpy_helper as nh
src,dst=sys.argv[1:3]; tmp=dst+'.fixed'
so=o.SessionOptions(); so.log_severity_level=3; so.add_free_dimension_override_by_name('batch',1); so.graph_optimization_level=o.GraphOptimizationLevel.ORT_ENABLE_BASIC; so.optimized_model_filepath=tmp
o.InferenceSession(src,so,providers=['CPUExecutionProvider']); m=onnx.load(tmp); os.remove(tmp); g=m.graph
I={i.name:nh.to_array(i) for i in g.initializer}; make={x:n for n in g.node for x in n.output}; use=collections.defaultdict(list); [use[x].append(n) for n in g.node for x in n.input]
def const(n): return next(I[x] for x in n.input if x in I and I[x].ndim==2)
def var(n): return next(x for x in n.input if x not in I)
def up(x,*ops):  # back over the ops named, to what they were fed
    while make[x].op_type in ops: x=var(make[x])
    return x
drop,add,extra=set(),{},{}
def init(name,a): extra[name]=a.astype(np.float32); return name
blocks=0
for conv in [n for n in g.node if n.op_type=='Conv']:
    r=make.get(conv.input[0])
    if r is None or r.op_type!='Reshape' or make.get(r.input[0]) is None or make[r.input[0]].op_type!='Transpose': continue
    cat=make[make[r.input[0]].input[0]]
    if cat.op_type!='Concat': continue
    re_,im_=(make[up(x,'Unsqueeze','Div','Squeeze')] for x in cat.input); assert (re_.op_type,im_.op_type)==('Sub','Add')
    def half(x): n=make[x]; right=make[up(var(n),'Unsqueeze','Transpose','Div')]; assert n.op_type==right.op_type=='MatMul'; return const(n),const(right),var(right)
    (k2,a0,x0),(k3,b0,x1)=map(half,re_.input); p=[half(x) for x in im_.input]; assert x0==x1==p[0][2]==p[1][2]; k4=next(k for k,c,_ in p if c is a0 or np.array_equal(c,a0)); k5=next(k for k,c,_ in p if np.array_equal(c,b0)); assert not np.array_equal(a0,b0)
    relu=use[conv.output[0]][0]; assert relu.op_type=='Relu'; back=use[relu.output[0]][0]; assert back.op_type=='Reshape'
    gat={int(I[n.input[1]]):n.output[0] for n in use[use[back.output[0]][0].output[0]]}; assert set(gat)=={0,1}
    # what the block ends in: the only Sub of two Einsums over the whole width
    seen,todo,end=set(),list(gat.values()),None
    while todo:
        x=todo.pop()
        for n in use[x]:
            if id(n) in seen: continue
            seen.add(id(n))
            if n.op_type=='Transpose' and list(n.attribute[0].ints)==[1,2,3,0]: end=n; continue
            todo+=list(n.output)
    sub=make[up(end.input[0],'Div')]; assert sub.op_type=='Sub'
    def whole(x):  # an Einsum over the width: its matrix and the Add/Sub over the height it is fed with
        e=make[up(x,'Reshape')]; assert e.op_type=='Einsum'; y=up(e.input[1],'Reshape','Transpose'); c=make[y]; assert c.op_type=='Concat'; return I[e.input[0]],make[up(c.input[0],'Div')]
    (w0,xr),(w1,xi)=map(whole,sub.input); assert (xr.op_type,xi.op_type)==('Sub','Add')
    def fed(x):
        e=make[up(x,'Reshape')]; assert e.op_type=='Einsum'; y=e.input[1]
        while y not in gat.values(): y=make[y].input[0]
        return I[e.input[0]],0 if y==gat[0] else 1
    (e0,q0),(e1,q1)=map(fed,xr.input); assert (q0,q1)==(0,1); f=[fed(x) for x in xi.input]; e2=next(k for k,q in f if q==0); e3=next(k for k,q in f if q==1)
    n=w0.shape[0]; h=n//2; P,Q=w0[:,:h+1].copy(),w1[:,:h+1].copy(); P[:,1:h]+=w0[:,:h:-1]; Q[:,1:h]-=w1[:,:h:-1]; s=float(np.sqrt(n)); b=f'lean{blocks}_'; ch=I[conv.input[1]].shape[1]//2; perm=np.r_[0:2*ch:2,1:2*ch:2]
    W=I[conv.input[1]]; N=[]
    def mm(a,c,out): N.append(H.make_node('MatMul',[a,c],[b+out],name=b+out)); return b+out
    def op(t,i,out,**k): N.append(H.make_node(t,i,[b+out],name=b+out,**k)); return b+out
    A=mm(x0,init(b+'cw',a0/s),'A'); B=mm(x0,init(b+'sw',b0/s),'B')
    R=op('Sub',[mm(init(b+'k2',k2/s),A,'r0'),mm(init(b+'k3',k3/s),B,'r1')],'R'); M=op('Add',[mm(init(b+'k4',k4/s),A,'m0'),mm(init(b+'k5',k5/s),B,'m1')],'M')
    c=op('Concat',[R,M],'in',axis=1); cn=H.make_node('Conv',[c,init(b+'w',W[perm][:,perm]),init(b+'b',I[conv.input[2]][perm])],[b+'conv'],name=b+'conv'); cn.attribute.extend(conv.attribute); N.append(cn); y=op('Relu',[b+'conv'],'relu')
    N.append(H.make_node('Split',[y,init(b+'split',np.zeros(1))],[b+'yr',b+'yi'],name=b+'splitter',axis=1)); extra[b+'split']=np.array([ch,ch],np.int64)
    X=op('Sub',[mm(init(b+'e0',e0/s),b+'yr','x0'),mm(init(b+'e1',e1/s),b+'yi','x1')],'X'); Y=op('Add',[mm(init(b+'e2',e2/s),b+'yr','y0'),mm(init(b+'e3',e3/s),b+'yi','y1')],'Y')
    u,v=mm(X,init(b+'p',P.T/s),'u'),mm(Y,init(b+'q',Q.T/s),'v'); N.append(H.make_node('Sub',[u,v],[end.output[0]],name=b+'out')); add[id(end)]=N; drop.add(id(end)); drop|={id(conv),id(relu)}; blocks+=1
nodes=[]
for n in g.node: nodes+=add.get(id(n),[] if id(n) in drop else [n])
need=[x.name for x in g.output]; mk={x:n for n in nodes for x in n.output}; keep=set()  # what nothing asks for any more
while need:
    x=need.pop(); n=mk.get(x)
    if n is not None and id(n) not in keep: keep.add(id(n)); need+=list(n.input)
nodes=[n for n in nodes if id(n) in keep]; used={x for n in nodes for x in n.input}
arr=[i for i in g.initializer if i.name in used]+[nh.from_array(a,k) for k,a in extra.items()]
del g.node[:],g.initializer[:],g.value_info[:]; g.node.extend(nodes); g.initializer.extend(arr); onnx.checker.check_model(m); onnx.save(m,dst)
print('blocks',blocks,'nodes',len(nodes),collections.Counter(n.op_type for n in nodes).most_common(12),'MB',os.path.getsize(dst)>>20)
