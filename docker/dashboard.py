#!/usr/bin/env python3
import base64,json,os,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.request import Request,urlopen
CONF="/config/bitcoin.conf"
def rpc():
    if not os.path.isfile(CONF): raise RuntimeError("Node configuration has not been created yet.")
    cfg={}
    with open(CONF,encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.lstrip().startswith("#"):
                k,v=line.strip().split("=",1);cfg[k]=v
    token=base64.b64encode((cfg["rpcuser"]+":"+cfg["rpcpassword"]).encode()).decode()
    body=json.dumps({"jsonrpc":"1.0","id":"btc1","method":"getblockchaininfo","params":[]}).encode()
    req=Request("http://wx256-min-btc1-node:8332/",data=body,headers={"Authorization":"Basic "+token,"Content-Type":"application/json"})
    with urlopen(req,timeout=8) as res: result=json.loads(res.read())
    if result.get("error"): raise RuntimeError(result["error"].get("message","RPC error"))
    return result["result"]
class Handler(BaseHTTPRequestHandler):
    def send(self,status,data,kind="application/json"):
        raw=data if isinstance(data,bytes) else data.encode()
        self.send_response(status);self.send_header("Content-Type",kind);self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_GET(self):
        if self.path=="/":
            with open("/opt/index.html","rb") as f:self.send(200,f.read(),"text/html; charset=utf-8")
        elif self.path=="/api/status":
            try:self.send(200,json.dumps({"ok":True,"checked_at":int(time.time()),"node":rpc()}))
            except Exception as e:self.send(503,json.dumps({"ok":False,"error":str(e),"checked_at":int(time.time())}))
        else:self.send(404,"Not found","text/plain")
    def log_message(self,*args):pass
ThreadingHTTPServer(("0.0.0.0",21000),Handler).serve_forever()
