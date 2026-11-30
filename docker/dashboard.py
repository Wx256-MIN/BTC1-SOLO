#!/usr/bin/env python3
import base64, json, os, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen

CONF_PATH = "/config/bitcoin.conf"

def read_conf():
    if not os.path.isfile(CONF_PATH):
        raise RuntimeError("Node configuration is not generated yet. Create /config/btc1.env with BTC1_ADDRESS and DATUM_PASSWORD, then restart the node.")
    values={}
    with open(CONF_PATH,encoding="utf-8") as f:
        for line in f:
            line=line.strip()
            if line and not line.startswith("#") and "=" in line:
                k,v=line.split("=",1); values[k]=v
    for key in ("rpcuser", "rpcpassword"):
        if not values.get(key):
            raise RuntimeError("Node configuration is incomplete: missing " + key)
    return values

def rpc(method):
    conf=read_conf()
    token=base64.b64encode((conf["rpcuser"]+":"+conf["rpcpassword"]).encode()).decode()
    body=json.dumps({"jsonrpc":"1.0","id":"btc1-dashboard","method":method,"params":[]}).encode()
    req=Request("http://wx256-min-btc1-node:8332/",data=body,headers={"Authorization":"Basic "+token,"Content-Type":"application/json"})
    with urlopen(req,timeout=5) as res:
        obj=json.loads(res.read())
    if obj.get("error"): raise RuntimeError(obj["error"].get("message","RPC error"))
    return obj["result"]

class Handler(BaseHTTPRequestHandler):
    def respond(self,status,data,kind="application/json"):
        raw=data if isinstance(data,bytes) else data.encode()
        self.send_response(status); self.send_header("Content-Type",kind); self.send_header("Cache-Control","no-store"); self.send_header("Content-Length",str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        if self.path in ("/","/index.html"):
            with open("/opt/index.html","rb") as f: self.respond(200,f.read(),"text/html; charset=utf-8")
        elif self.path=="/api/status":
            try:
                chain=rpc("getblockchaininfo"); datum=rpc("getdatuminfo")
                self.respond(200,json.dumps({"ok":True,"checked_at":int(time.time()),"chain":chain,"datum":datum}))
            except Exception as e:
                self.respond(503,json.dumps({"ok":False,"error":str(e),"checked_at":int(time.time())}))
        else: self.respond(404,"not found","text/plain")
    def log_message(self,*args): pass

ThreadingHTTPServer(("0.0.0.0",21000),Handler).serve_forever()
