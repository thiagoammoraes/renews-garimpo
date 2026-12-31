#!/usr/bin/env python3
"""renews · garimpo de notícias (sem IA).

Roda a cada 5 min no GitHub Actions. Lê RSS, Google Notícias, Daily Journal e (a cada 15 min) as contas do X
pelo Apify; junta repetidas, joga fora o lixo, classifica por editoria e dá nota. Grava em DADOS/:
  fila.json      tudo o que passou, das últimas 18 h, da maior nota para a menor (as rodadas leem isto)
  lote.json      a cada 30 min, as 10 melhores NOVAS (só se alguma passar da nota mínima)
  urgentes.json  Copom, Fed, fato relevante etc., na hora (a varredura de breaking lê isto)
  estado.json    memória do robô (vistos, custo do X, último lote)
  relatorio.json números da última rodada (novas, descartadas, erros por fonte)

Uso: python garimpo.py [pasta_dados]   (padrão: ./dados)
Variáveis: APIFY_TOKEN (opcional; sem ele o X fica de fora), AVISO_URL (opcional; webhook para urgentes).
"""
import hashlib, html, json, os, re, sys, time, unicodedata
import concurrent.futures as cf
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus, urlparse

import feedparser, requests, yaml

AQUI = os.path.dirname(os.path.abspath(__file__))
DADOS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(AQUI, "dados")
CFG = yaml.safe_load(open(os.path.join(AQUI, "fontes.yaml"), encoding="utf-8"))
REG = yaml.safe_load(open(os.path.join(AQUI, "regras.yaml"), encoding="utf-8"))
UA = {"User-Agent": "Mozilla/5.0 (compatible; renews-garimpo/1.0)"}
AGORA = datetime.now(timezone.utc)
BRT = timezone(timedelta(hours=-3))
JANELA = timedelta(hours=CFG.get("janela_horas", 18))


# ---------- utilidades ----------
def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s).strip()

def limpa_html(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).replace("​", "").strip()

PARADAS = set("a o as os de da do das dos e em no na nos nas um uma para por com que se ao aos the of to in and for on at is "
              "are with from by after as its it's diz afirma segundo apos sobre mais vai pode deve ja".split())

def tokens(titulo):
    return {t for t in re.findall(r"[a-z0-9]+(?:[,.][0-9]+)?", norm(titulo))
            if (len(t) > 2 or t[0].isdigit()) and t not in PARADAS}

def dominio(url):
    d = urlparse(url or "").netloc.lower()
    return d[4:] if d.startswith("www.") else d

def veiculo_de(dom):
    for k, v in CFG["veiculos"].items():
        if dom == k or dom.endswith("." + k):
            return v
    return None

def eh_paywall(dom):
    return any(dom == p or dom.endswith("." + p) for p in CFG.get("paywall", []))

def data_de(e):
    for k in ("published", "updated", "pubDate", "dc_date"):
        v = e.get(k)
        if not v:
            continue
        try:
            d = parsedate_to_datetime(v)
        except Exception:
            try:
                d = datetime.fromisoformat(v.replace("Z", "+00:00"))
            except Exception:
                continue
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc)
    return None

def iso(d):
    return d.astimezone(timezone.utc).isoformat(timespec="seconds") if d else None

def ler_json(nome, padrao):
    try:
        return json.load(open(os.path.join(DADOS, nome), encoding="utf-8"))
    except Exception:
        return padrao

def gravar_json(nome, obj):
    os.makedirs(DADOS, exist_ok=True)
    tmp = os.path.join(DADOS, nome + ".tmp")
    json.dump(obj, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(DADOS, nome))


# ---------- coleta ----------
def item(titulo, url, fonte, tipo, data, resumo="", extra=None):
    t = limpa_html(titulo)
    if not t or not url:
        return None
    it = {"titulo": t, "url": url, "fonte": fonte, "tipo": tipo, "publicado": iso(data),
          "resumo": limpa_html(resumo)[:280]}
    if extra:
        it.update(extra)
    return it

def ler_rss(f):
    r = requests.get(f["url"], headers=UA, timeout=25)
    r.raise_for_status()
    p = feedparser.parse(r.content)
    out = []
    for e in p.entries[:60]:
        d = data_de(e)
        tit, res = e.get("title") or "", e.get("summary", "")
        generico = r"^((video|image|photo|quote) )?post from|^view (video|image)|^\[no title\]"
        if re.match(generico, tit.strip(), re.I) or not tit.strip():
            tit = limpa_html(res)[:200]
            if not tit or re.match(generico, tit, re.I):
                continue
        out.append(item(tit, e.get("link"), f["nome"], f["tipo"], d, res))
    return out

def gnews_url(q, lingua):
    if lingua == "en":
        return f"https://news.google.com/rss/search?q={quote_plus(q + ' when:2h')}&hl=en-US&gl=US&ceid=US:en"
    return f"https://news.google.com/rss/search?q={quote_plus(q + ' when:2h')}&hl=pt-BR&gl=BR&ceid=BR:pt-419"

def ler_gnews(q, lingua):
    r = requests.get(gnews_url(q, lingua), headers=UA, timeout=25)
    r.raise_for_status()
    out = []
    for e in feedparser.parse(r.content).entries[:30]:
        src = e.get("source") or {}
        nome_src, href = src.get("title", ""), src.get("href", "")
        titulo = e.get("title", "")
        if nome_src and titulo.endswith(" - " + nome_src):
            titulo = titulo[: -len(nome_src) - 3]
        dom = dominio(href)
        v = veiculo_de(dom)
        tipo = "pista" if (not v or eh_paywall(dom)) else "veiculo"
        out.append(item(titulo, e.get("link"), v or nome_src or dom, tipo, data_de(e), "",
                        {"via": "google", "dominio": dom}))
    return out

def ler_daily_journal():
    dj = CFG["daily_journal"]
    r = requests.get(dj["url"], params={"limit": dj.get("limite", 50)}, headers=UA, timeout=25)
    r.raise_for_status()
    out = []
    for x in r.json().get("items", []):
        d = None
        try:
            d = datetime.fromisoformat(x.get("published_at", "").replace("Z", "+00:00"))
        except Exception:
            pass
        out.append(item(x.get("title"), x.get("url"), "Daily Journal", "pista", d, x.get("description", ""),
                        {"via": "dailyjournal", "api_url": x.get("api_url")}))
    return out

def ler_x(estado):
    """Contas do X pelo Apify. Respeita o intervalo e o teto mensal. Devolve (itens, nota_de_status)."""
    xc = CFG["x"]
    tok = os.environ.get("APIFY_TOKEN", "").strip()
    if not tok:
        return [], "sem APIFY_TOKEN"
    xs = estado.setdefault("x", {})
    mes = AGORA.strftime("%Y-%m")
    if xs.get("mes") != mes:
        xs.update({"mes": mes, "gasto_usd": 0.0, "buscas": 0, "itens": 0})
    if xs["gasto_usd"] >= xc["teto_usd_mes"]:
        return [], f"teto do mês atingido (US$ {xs['gasto_usd']:.2f})"
    ult = xs.get("ultima_busca", 0)
    if time.time() - ult < xc["a_cada_min"] * 60 - 30:
        return [], "fora do intervalo"
    since = max(int(ult or (time.time() - 3 * 3600)) - 120, int(time.time()) - 18 * 3600)
    # este robô devolve lista vazia com since_time: e since_id:; só aceita since: com data e hora em UTC
    desde = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%d_%H:%M:%S_UTC")
    q = "(" + " OR ".join(f"from:{c}" for c in xc["contas"]) + f") since:{desde} -filter:replies -filter:nativeretweets"
    r = requests.post(
        "https://api.apify.com/v2/acts/apidojo~tweet-scraper/run-sync-get-dataset-items",
        params={"timeout": 120}, headers={"Authorization": f"Bearer {tok}"},
        json={"searchTerms": [q], "maxItems": xc["max_itens"], "sort": "Latest"}, timeout=150)
    r.raise_for_status()
    dados = r.json() if r.content else []
    xs["ultima_busca"] = int(time.time())
    xs["buscas"] += 1
    xs["itens"] += len(dados)
    xs["gasto_usd"] = round(xs["gasto_usd"] + max(xc["usd_minimo_por_busca"], len(dados) * xc["usd_por_item"]), 4)
    out = []
    for p in dados:
        if str(p.get("id")) in ("-1", "", "None") or p.get("isReply") or p.get("isRetweet"):
            continue
        url = p.get("url") or p.get("twitterUrl") or ""
        m = re.search(r"(?:x|twitter)\.com/([^/]+)/status", url)
        conta = m.group(1) if m else "X"
        d = None
        try:
            d = datetime.strptime(p.get("createdAt", ""), "%a %b %d %H:%M:%S %z %Y")
        except Exception:
            pass
        eng = (p.get("likeCount") or 0) + 2 * ((p.get("retweetCount") or 0) + (p.get("quoteCount") or 0)) + (p.get("replyCount") or 0)
        texto = p.get("text") or ""
        out.append(item(texto.split("\n")[0][:200], url, f"X @{conta}", "pista_x", d, texto,
                        {"via": "x", "engajamento": eng, "views": p.get("viewCount") or 0}))
    return out, f"{len(dados)} posts (US$ {xs['gasto_usd']:.2f} no mês)"


# ---------- filtro, editoria, nota ----------
RX_DESC = {k: re.compile(v) for k, v in REG["descarte"].items()}
RX_SALVA = re.compile(REG["salva"])
RX_ED = [(e["id"], re.compile(e["re"])) for e in REG["editorias"]]
RX_URG = [re.compile(x) for x in REG["urgente"]]

def motivo_descarte(it):
    if it["tipo"] in ("pista_x", "primaria"):
        return None
    txt = norm(it["titulo"] + " " + it.get("resumo", ""))
    tit = norm(it["titulo"])
    if RX_SALVA.search(txt):
        return None
    for k, rx in RX_DESC.items():
        alvo = tit if k in ("opiniao", "servico", "cotacao") else txt
        if rx.search(alvo):
            return k
    return None

def editoria(txt):
    for eid, rx in RX_ED:
        if rx.search(txt):
            return eid
    return "emalta"

ED_ARTE = {"business_ma": "business", "business_ipo": "business", "business_resultado": "business"}

def eh_urgente(it, txt):
    if it["tipo"] == "pista_x":
        return False  # rótulo "BREAKING" do X não vale nada (roteiro)
    if it["fonte"] in REG.get("fontes_urgentes", []):
        return True
    return any(rx.search(txt) for rx in RX_URG)


# ---------- agrupar repetidas ----------
def agrupar(itens):
    grupos = []  # cada grupo: {"tok": set, "itens": [...]}
    for it in itens:
        tk = tokens(it["titulo"])
        if not tk:
            continue
        melhor, sim = None, 0.0
        for g in grupos:
            inter = len(tk & g["tok"])
            if inter < 3:
                continue
            s = inter / min(len(tk), len(g["tok"]))
            j = inter / len(tk | g["tok"])
            sc = max(j, s * 0.85)
            if sc > sim:
                melhor, sim = g, sc
        if melhor and sim >= 0.5:
            melhor["itens"].append(it)
            melhor["tok"] |= tk
        else:
            grupos.append({"tok": set(tk), "itens": [it]})
    return grupos

PRIOR_TIPO = {"veiculo": 0, "primaria": 1, "pista": 2, "pista_x": 3}

def montar(grupo):
    its = sorted(grupo["itens"], key=lambda i: (PRIOR_TIPO.get(i["tipo"], 9), i.get("via") == "google", i["publicado"] or ""))
    cab = its[0]
    txt = norm(" ".join(i["titulo"] + " " + i.get("resumo", "") for i in its))
    ed = editoria(txt)
    P = REG["pontos"]
    nota = P["base"] + P["editoria"].get(ed, 0)
    fontes = []
    for i in its:
        if i["fonte"] not in fontes:
            fontes.append(i["fonte"])
    tipos = {i["tipo"] for i in its}
    sinais = []
    if "veiculo" in tipos:
        nota += P["veiculo_da_lista"]; sinais.append("veiculo")
    else:
        nota += P["so_pista"]; sinais.append("so_pista")
    extra = min(3, len(fontes) - 1)
    if extra > 0:
        nota += extra * P["por_fonte_extra"]; sinais.append(f"{len(fontes)}_fontes")
    if "primaria" in tipos:
        nota += P["primaria"]; sinais.append("primaria")
    if "pista_x" in tipos:
        nota += P["pista_x"]; sinais.append("pista_x")
    if re.search(r"\b(bilhao|bilhoes|billion|bi\b|tri\b|trilhao)", norm(cab["titulo"])):
        nota += P["valor_bilhao"]; sinais.append("bilhao")
    urg = any(eh_urgente(i, norm(i["titulo"] + " " + i.get("resumo", ""))) for i in its)
    datas = [i["publicado"] for i in its if i["publicado"]]
    chave = hashlib.sha1(" ".join(sorted(tokens(cab["titulo"]))).encode()).hexdigest()[:12]
    return {
        "id": chave,
        "titulo": cab["titulo"],
        "resumo": next((i["resumo"] for i in its if i.get("resumo")), ""),
        "editoria": ED_ARTE.get(ed, ed),
        "tema": ed,
        "nota": nota,
        "urgente": urg,
        "sinais": sinais,
        "fontes": [{"fonte": i["fonte"], "tipo": i["tipo"], "url": i["url"], "publicado": i["publicado"],
                    **({"engajamento": i["engajamento"]} if "engajamento" in i else {}),
                    **({"api_url": i["api_url"]} if i.get("api_url") else {})} for i in its][:8],
        "publicado": min(datas) if datas else None,
    }


# ---------- rodada ----------
def main():
    t0 = time.time()
    estado = ler_json("estado.json", {})
    vistos = estado.setdefault("vistos", {})  # url → primeira vez visto (epoch)
    erros, cont = {}, {}

    tarefas = []
    for f in CFG["rss"]:
        tarefas.append((f"rss:{f['nome']}:{f['url']}", lambda f=f: ler_rss(f)))
    for lingua, qs in CFG["google_noticias"].items():
        for q in qs:
            tarefas.append((f"google:{lingua}:{q}", lambda q=q, l=lingua: ler_gnews(q, l)))
    tarefas.append(("dailyjournal", ler_daily_journal))

    brutos = []
    with cf.ThreadPoolExecutor(12) as ex:
        futs = {ex.submit(fn): nome for nome, fn in tarefas}
        for fu in cf.as_completed(futs):
            nome = futs[fu]
            try:
                r = [x for x in fu.result() if x]
                cont[nome] = len(r)
                brutos += r
            except Exception as e:
                erros[nome] = f"{e.__class__.__name__}: {str(e)[:160]}"
    try:
        xi, xnota = ler_x(estado)
        brutos += [x for x in xi if x]
        cont["x"] = xnota
    except requests.HTTPError as e:
        erros["x"] = f"HTTP {e.response.status_code} no Apify" + (" (token inválido)" if e.response.status_code == 401 else "")
    except Exception as e:
        erros["x"] = e.__class__.__name__

    # novas = URL nunca vista e (sem data ou dentro da janela)
    limite = AGORA - JANELA
    novas, velhas = [], 0
    for it in brutos:
        pub = datetime.fromisoformat(it["publicado"]) if it["publicado"] else None
        if pub and pub < limite:
            velhas += 1
            continue
        if pub and pub > AGORA + timedelta(hours=1):  # data futura = errada
            it["publicado"] = None
        k2 = "t:" + hashlib.sha1((it["fonte"] + "|" + norm(it["titulo"])).encode()).hexdigest()[:16]
        if it["url"] in vistos or k2 in vistos:
            continue
        vistos[it["url"]] = vistos[k2] = int(time.time())
        it["visto"] = iso(AGORA)
        novas.append(it)

    descartadas = {}
    boas = []
    for it in novas:
        m = motivo_descarte(it)
        if m:
            descartadas[m] = descartadas.get(m, 0) + 1
        else:
            boas.append(it)

    # junta com o que já está na fila (itens das últimas 18 h) para agrupar de novo
    pool = ler_json("pool.json", [])
    pool = [i for i in pool if (i.get("publicado") or i.get("visto") or "") >= iso(limite)]
    pool += boas
    gravar_json("pool.json", pool)

    fila = [montar(g) for g in agrupar(sorted(pool, key=lambda i: i.get("publicado") or i["visto"]))]
    ids_novos, urls_boas = set(), {b["url"] for b in boas}
    for g in fila:
        g["novo"] = any(f["url"] in urls_boas for f in g["fontes"])
        if g["novo"]:
            ids_novos.add(g["id"])
    fila.sort(key=lambda g: g["publicado"] or "", reverse=True)
    fila.sort(key=lambda g: -g["nota"])
    gravar_json("fila.json", {"gerado": iso(AGORA), "gerado_brt": AGORA.astimezone(BRT).strftime("%d/%m %H:%M"),
                              "janela_h": JANELA.total_seconds() / 3600, "total": len(fila),
                              "itens": [{k: v for k, v in g.items() if k != "novo"} for g in fila]})

    # urgentes: grupos novos marcados como urgentes (guardados 24 h)
    urg = ler_json("urgentes.json", {"itens": []})["itens"]
    ja = {u["id"] for u in urg}
    novos_urg = [g for g in fila if g["urgente"] and g["id"] in ids_novos and g["id"] not in ja]
    for g in novos_urg:
        urg.append({**{k: v for k, v in g.items() if k != "novo"}, "sinalizado": iso(AGORA)})
    urg = [u for u in urg if u["sinalizado"] >= iso(AGORA - timedelta(hours=24))]
    gravar_json("urgentes.json", {"gerado": iso(AGORA), "itens": sorted(urg, key=lambda u: u["sinalizado"], reverse=True)})
    aviso_url = os.environ.get("AVISO_URL", "").strip()
    if aviso_url and novos_urg:
        for g in novos_urg[:3]:
            try:
                requests.post(aviso_url, data={"tipo": "aviso", "post_id": "garimpo", "versao": "1",
                                               "texto": f"🚨 Garimpo: {g['titulo']} ({', '.join(f['fonte'] for f in g['fontes'][:3])})"},
                              timeout=15)
            except Exception as e:
                erros["aviso"] = str(e)[:120]

    # lote a cada 30 min: as 10 melhores que entraram desde o último lote
    lote_info = "aguardando"
    ult_lote = estado.get("ultimo_lote", 0)
    pend = set(estado.get("pendentes_lote", [])) | ids_novos
    if time.time() - ult_lote >= CFG["lote_min"] * 60 - 60:
        cand = [g for g in fila if g["id"] in pend and g["nota"] >= CFG["nota_minima_lote"]]
        cand.sort(key=lambda g: -g["nota"])
        estado["ultimo_lote"] = int(time.time())
        estado["pendentes_lote"] = []
        if cand:
            gravar_json("lote.json", {"gerado": iso(AGORA), "gerado_brt": AGORA.astimezone(BRT).strftime("%d/%m %H:%M"),
                                      "candidatas": len(cand),
                                      "itens": [{k: v for k, v in g.items() if k != "novo"} for g in cand[:CFG["lote_tamanho"]]]})
            lote_info = f"lote com {min(len(cand), CFG['lote_tamanho'])} de {len(cand)}"
        else:
            lote_info = "sem novidade (lote anterior mantido)"
    else:
        estado["pendentes_lote"] = sorted(pend)

    # memória: esquece URLs com mais de 72 h
    corte = time.time() - 72 * 3600
    estado["vistos"] = {u: t for u, t in vistos.items() if t >= corte}
    gravar_json("estado.json", estado)

    rel = {"gerado": iso(AGORA), "gerado_brt": AGORA.astimezone(BRT).strftime("%d/%m %H:%M"),
           "segundos": round(time.time() - t0, 1), "lidas": len(brutos), "fora_da_janela": velhas,
           "novas": len(novas), "descartadas": sum(descartadas.values()), "motivos": descartadas,
           "relevantes": len(boas), "na_fila": len(fila), "urgentes_novos": len(novos_urg), "lote": lote_info,
           "x": cont.get("x"), "erros": erros, "por_fonte": cont}
    gravar_json("relatorio.json", rel)
    print(json.dumps({k: v for k, v in rel.items() if k != "por_fonte"}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
