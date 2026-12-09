#!/usr/bin/env python3
import base64,json,os,re,tempfile,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.request import Request,urlopen
CONF="/config/bitcoin.conf"
def config():
    if not os.path.isfile(CONF): raise RuntimeError("Node configuration is not ready.")
    values={}
    with open(CONF,encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.lstrip().startswith("#"):
                k,v=line.strip().split("=",1);values[k]=v
    return values
def rpc(method):
    c=config()
    token=base64.b64encode((c["rpcuser"]+":"+c["rpcpassword"]).encode()).decode()
    body=json.dumps({"jsonrpc":"1.0","id":"btc1","method":method,"params":[]}).encode()
    req=Request("http://wx256-min-btc1-node:8332/",data=body,headers={"Authorization":"Basic "+token,"Content-Type":"application/json"})
    with urlopen(req,timeout=25) as res: out=json.loads(res.read())
    if out.get("error"): raise RuntimeError(out["error"].get("message","RPC error"))
    return out["result"]
def save_prune(target):
    if not os.path.isfile(CONF): raise RuntimeError("Node config is not available yet.")
    with open(CONF,encoding="utf-8") as f: lines=f.readlines()
    found=False;new=[]
    for line in lines:
        if line.strip().startswith("prune="):
            if not found:new.append("prune="+str(target)+"\n");found=True
        else:new.append(line)
    if not found:new.append("prune="+str(target)+"\n")
    fd,tmp=tempfile.mkstemp(prefix=".btc1-conf-",dir="/config")
    try:
        os.fchmod(fd,0o600);os.fchown(fd,10001,10001)
        with os.fdopen(fd,"w",encoding="utf-8") as f:f.writelines(new);f.flush();os.fsync(f.fileno())
        os.replace(tmp,CONF)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
FAVICON_SVG=b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256"><rect width="256" height="256" rx="48" fill="#171717"/><circle cx="128" cy="128" r="82" fill="none" stroke="#f7931a" stroke-width="18"/><path d="M111 67v122m32-122v122M80 99h87c33 0 33 49 0 49H80m0-49h72c32 0 32 47 0 47H80" fill="none" stroke="#f7931a" stroke-width="15" stroke-linecap="round" stroke-linejoin="round"/></svg>'
class Handler(BaseHTTPRequestHandler):
    def send(self,status,data,kind="application/json"):
        raw=data if isinstance(data,bytes) else data.encode()
        self.send_response(status);self.send_header("Content-Type",kind);self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_GET(self):
        if self.path=="/":
            with open("/opt/index.html","rb") as f:self.send(200,f.read(),"text/html; charset=utf-8")
        elif self.path in ("/favicon.svg","/favicon.ico"):
            self.send(200,FAVICON_SVG,"image/svg+xml")
        elif self.path=="/api/status":
            try:
                node=rpc("getblockchaininfo");net=rpc("getnetworkinfo");c=config()
                self.send(200,json.dumps({"ok":True,"checked_at":int(time.time()),"node":node,"network":net,"prune_target_mib":int(c.get("prune","0"))}))
            except Exception as e:self.send(503,json.dumps({"ok":False,"error":str(e),"checked_at":int(time.time())}))
        elif self.path=="/api/rpc":
            try:
                c=config()
                self.send(200,json.dumps({"ok":True,"host":"wx256-min-btc1-node","port":int(c.get("rpcport","8332")),"user":c.get("rpcuser",""),"password":c.get("rpcpassword","")}))
            except Exception as e:self.send(503,json.dumps({"ok":False,"error":str(e)}))
        else:self.send(404,"Not found","text/plain")
    def do_POST(self):
        if self.path!="/api/pruning":self.send(404,{"ok":False,"error":"Not found"});return
        try:
            length=int(self.headers.get("Content-Length","0"))
            if length<2 or length>128:raise ValueError("Invalid request.")
            data=json.loads(self.rfile.read(length));target=data.get("prune_target_mib")
            if type(target) is not int or target not in (0,2048,5120,10240,51200):raise ValueError("Choose Full node, 2 GB, 5 GB, 10 GB or 50 GB.")
            save_prune(target)
            self.send(200,json.dumps({"ok":True,"message":"Saved. Restart Bitcoin Purity Node from Umbrel to apply the new pruning setting."}))
        except Exception as e:self.send(400,json.dumps({"ok":False,"error":str(e)}))
    def log_message(self,*args):pass
ThreadingHTTPServer(("0.0.0.0",21000),Handler).serve_forever()
