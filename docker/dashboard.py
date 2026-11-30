#!/usr/bin/env python3
import base64, json, os, re, tempfile, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
CONF_PATH="/config/bitcoin.conf"
ENV_PATH="/config/btc1.env"
def read_conf():
    if not os.path.isfile(CONF_PATH): raise RuntimeError("Complete first-time setup below to configure your BTC1 node.")
    values={}
    with open(CONF_PATH,encoding="utf-8") as f:
        for line in f:
            line=line.strip()
            if line and not line.startswith("#") and "=" in line:
                k,v=line.split("=",1); values[k]=v
    for key in ("rpcuser","rpcpassword"):
        if not values.get(key): raise RuntimeError("Node configuration is incomplete: missing "+key)
    return values
def rpc(method):
    conf=read_conf()
    token=base64.b64encode((conf["rpcuser"]+":"+conf["rpcpassword"]).encode()).decode()
    body=json.dumps({"jsonrpc":"1.0","id":"btc1-dashboard","method":method,"params":[]}).encode()
    req=Request("http://wx256-min-btc1-node:8332/",data=body,headers={"Authorization":"Basic "+token,"Content-Type":"application/json"})
    with urlopen(req,timeout=5) as res: obj=json.loads(res.read())
    if obj.get("error"): raise RuntimeError(obj["error"].get("message","RPC error"))
    return obj["result"]
class Handler(BaseHTTPRequestHandler):
    def respond(self,status,data,kind="application/json"):
        raw=data if isinstance(data,bytes) else data.encode()
        self.send_response(status); self.send_header("Content-Type",kind); self.send_header("Cache-Control","no-store"); self.send_header("X-Content-Type-Options","nosniff"); self.send_header("Content-Length",str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        if self.path in ("/","/index.html"):
            with open("/opt/index.html","rb") as f: self.respond(200,f.read(),"text/html; charset=utf-8")
        elif self.path=="/api/status":
            try:
                chain=rpc("getblockchaininfo"); datum=rpc("getdatuminfo")
                self.respond(200,json.dumps({"ok":True,"configured":True,"checked_at":int(time.time()),"chain":chain,"datum":datum}))
            except Exception as e:
                self.respond(503,json.dumps({"ok":False,"configured":os.path.isfile(CONF_PATH),"error":str(e),"checked_at":int(time.time())}))
        else: self.respond(404,"not found","text/plain")
    def do_POST(self):
        if self.path!="/api/setup": self.respond(404,json.dumps({"ok":False,"error":"Not found"})); return
        if os.path.exists(CONF_PATH) or os.path.exists(ENV_PATH):
            self.respond(409,json.dumps({"ok":False,"error":"Setup already exists. Refusing to overwrite node configuration."})); return
        try:
            length=int(self.headers.get("Content-Length","0"))
            if length<2 or length>4096: raise ValueError("Invalid request size.")
            payload=json.loads(self.rfile.read(length))
            address=payload.get("btc1_address","").strip()
            password=payload.get("datum_password","")
            if not isinstance(address,str) or not re.fullmatch(r"[A-Za-z0-9]{20,100}",address):
                raise ValueError("Enter a valid-looking BTC1/Purity mainnet payout address (20–100 letters or numbers).")
            forbidden=set(chr(x) for x in [32,34,36,39,92,96])
            if not isinstance(password,str) or len(password)<16 or len(password)>128 or any(ord(c)<33 or ord(c)>126 or c in forbidden for c in password):
                raise ValueError("DATUM password must be 16–128 printable characters; avoid quotes, backslashes, spaces and shell symbols.")
            os.makedirs("/config",exist_ok=True)
            fd,tmp=tempfile.mkstemp(prefix=".btc1-",dir="/config")
            try:
                os.fchmod(fd,0o600)
                with os.fdopen(fd,"w",encoding="utf-8") as f:
                    f.write("BTC1_ADDRESS="+address+"\nDATUM_PASSWORD="+password+"\nDATUM_PORT=23334\n")
                    f.flush(); os.fsync(f.fileno())
                if os.path.exists(CONF_PATH) or os.path.exists(ENV_PATH): raise FileExistsError("Setup was created by another request.")
                os.replace(tmp,ENV_PATH)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
            self.respond(201,json.dumps({"ok":True,"message":"Configuration saved securely. The node is starting; refresh status in a minute."}))
        except (ValueError,TypeError,json.JSONDecodeError) as e: self.respond(400,json.dumps({"ok":False,"error":str(e)}))
        except FileExistsError as e: self.respond(409,json.dumps({"ok":False,"error":str(e)}))
        except Exception: self.respond(500,json.dumps({"ok":False,"error":"Could not save setup. Check app storage permissions and try again."}))
    def log_message(self,*args): pass
ThreadingHTTPServer(("0.0.0.0",21000),Handler).serve_forever()
