"""Lê a geração dos inversores Fox (FoxESS Cloud OpenAPI) e grava só os números somados num Gist.

A chave da Fox e o token do GitHub vêm dos Secrets do repositório (variáveis de ambiente),
nunca deste arquivo. O Gist recebe apenas números: nenhum número de série, chave ou nome.
Só usa a biblioteca padrão do Python, sem nada para instalar.
"""
import datetime
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request

FOX = "https://www.foxesscloud.com"
API_KEY = os.environ["FOX_API_KEY"].strip()  # tira espaços e quebras de linha coladas sem querer
GIST_TOKEN = os.environ["GIST_TOKEN"].strip()
GIST_ID = os.environ["GIST_ID"]
FILE = "solar.json"


def call(req, who):
    """Faz a chamada e, se der erro, diz de qual serviço veio e o que ele respondeu."""
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{who} respondeu HTTP {e.code}: {e.read()[:300].decode(errors='replace')}") from None


MODE = {"auth": None}  # "token" (chave no cabeçalho token) ou "bearer" (Authorization: Bearer)


def fox(method, path, body=None, query=""):
    modes = [MODE["auth"]] if MODE["auth"] else ["token", "bearer"]
    last = None
    for mode in modes:
        ts = str(int(time.time() * 1000))
        # A Fox assina o caminho, a chave e a hora separados pelas barras literais "\\r\\n".
        sign = hashlib.md5(f"{path}\\r\\n{API_KEY}\\r\\n{ts}".encode()).hexdigest()
        headers = {"timestamp": ts, "signature": sign, "lang": "en",
                   "Content-Type": "application/json", "User-Agent": "solar-da-casa"}
        if mode == "token":
            headers["token"] = API_KEY
        else:
            headers["Authorization"] = f"Bearer {API_KEY}"
        req = urllib.request.Request(FOX + path + query,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     method=method, headers=headers)
        try:
            out = call(req, f"Fox {path} ({mode})")
        except RuntimeError as e:
            last = e
            if "HTTP 401" in str(e) and not MODE["auth"]:
                print(f"Fox recusou no modo {mode}, tentando o outro")
                continue
            raise
        if out.get("errno") != 0:
            raise RuntimeError(f"Fox {path}: errno {out.get('errno')} {out.get('msg')}")
        if not MODE["auth"]:
            MODE["auth"] = mode
            print(f"Fox aceitou a chave no modo {mode}")
        return out.get("result")
    raise last


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def main():
    print(f"Chave Fox com {len(API_KEY)} caracteres")
    devices = fox("POST", "/op/v0/device/list", {"currentPage": 1, "pageSize": 50})
    sns = [d["deviceSN"] for d in (devices or {}).get("data", []) if d.get("deviceSN")]
    if not sns:
        raise RuntimeError("Nenhum inversor encontrado na conta Fox")

    year = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).year
    tot = {"today": 0.0, "now": 0.0, "month": 0.0, "year": 0.0, "total": 0.0}
    for sn in sns:
        real = fox("POST", "/op/v1/device/real/query", {"sns": [sn], "variables": ["pvPower"]})
        for block in real or []:
            for item in block.get("datas", []):
                if item.get("variable") == "pvPower":
                    tot["now"] += num(item.get("value")) or 0.0

        gen = fox("GET", "/op/v0/device/generation", query=f"?sn={sn}") or {}
        tot["today"] += num(gen.get("today")) or 0.0
        tot["month"] += num(gen.get("month")) or 0.0
        tot["total"] += num(gen.get("cumulative")) or 0.0

        rep = fox("POST", "/op/v0/device/report/query",
                  {"sn": sn, "year": year, "dimension": "year", "variables": ["generation"]})
        for block in rep or []:
            if block.get("variable") == "generation":
                tot["year"] += sum(num(v) or 0.0 for v in block.get("values", []))

    data = {"at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "inversores": len(sns), **{k: round(v, 2) for k, v in tot.items()}}

    req = urllib.request.Request(
        f"https://api.github.com/gists/{GIST_ID}",
        data=json.dumps({"files": {FILE: {"content": json.dumps(data)}}}).encode(),
        method="PATCH",
        headers={"Authorization": f"Bearer {GIST_TOKEN}", "Accept": "application/vnd.github+json",
                 "User-Agent": "solar-da-casa"},
    )
    call(req, "GitHub Gist")
    print("Gist atualizado:", data)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # sem apagar o Gist: a última leitura boa fica lá
        print("Falhou:", e, file=sys.stderr)
        sys.exit(1)
