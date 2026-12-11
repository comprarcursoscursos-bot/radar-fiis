#!/usr/bin/env python3
"""Robô do Radar Swing Trade de FIIs.

A cada execução:
  1. baixa as cotações diárias dos FIIs (Yahoo Finance, atraso de ~15 min);
  2. processa os pregões já encerrados que ainda não processou: executa entradas
     pendentes na abertura, aplica stop / alvo / saída por tempo, procura sinais
     novos no fechamento;
  3. grava a memória da carteira em data/carteira.json e o painel do site em
     data/estado.json.

Uso:  python robo/radar.py              (dados reais)
      python robo/radar.py --sintetico  (preços inventados, só para testar)
"""
import argparse, json, math, os, random, datetime as dt
from zoneinfo import ZoneInfo

BRT = ZoneInfo("America/Sao_Paulo")
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARQ_CFG = os.path.join(RAIZ, "data", "config.json")
ARQ_CAR = os.path.join(RAIZ, "data", "carteira.json")
ARQ_EST = os.path.join(RAIZ, "data", "estado.json")
FECHAMENTO = dt.time(18, 30)  # depois disso o candle do dia é tratado como encerrado

PADRAO = dict(riskPct=.5, totalRiskPct=1, monthLossPct=3, ma="ema", fast=9, slow=21, lookback=20,
              brk=.3, volMult=1.3, minLiq=1_000_000, mode="reteste", retestWin=5, retestTol=.5,
              stopAtr=.5, rr=2, maxHold=15, rsiFilter=False, rsiMin=50, rsiMax=70, slip=.1, fee=.03,
              broker=0, maxChase=1, staleDays=4, irRate=20)
ATIVOS = {"BTLG11": "Logística", "XPML11": "Shoppings", "HGLG11": "Logística", "KNCR11": "Recebíveis",
          "MXRF11": "Recebíveis", "TRXF11": "Híbrido", "VISC11": "Shoppings", "GARE11": "Híbrido",
          "CPTS11": "Recebíveis", "HSML11": "Shoppings"}


# ---------------------------------------------------------------- dados
def baixar(ativos):
    import yfinance as yf
    out = {}
    for t in ativos:
        try:
            h = yf.Ticker(t + ".SA").history(period="2y", interval="1d", auto_adjust=False, actions=False)
        except Exception as e:  # um ativo com problema não derruba os outros
            print(f"[aviso] {t}: {e}")
            continue
        rows = []
        for idx, r in h.iterrows():
            vals = [float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"])]
            if any(math.isnan(x) or x <= 0 for x in vals):
                continue
            o, hi, lo, c = vals
            vol = float(r["Volume"]) if not math.isnan(float(r["Volume"])) else 0.0
            d = (idx.tz_convert(BRT) if idx.tzinfo else idx).date().isoformat()
            rows.append(dict(d=d, o=o, h=max(hi, o, c), l=min(lo, o, c), c=c, v=vol * c))
        if rows:
            out[t] = rows
        print(f"{t}: {len(rows)} pregões, último {rows[-1]['d'] if rows else '—'}")
    return out


def sintetico(n, hoje):
    """Preços INVENTADOS para testar o robô sem internet."""
    specs = {"FICT11": ("Fictício · logística", 101, 24000, 215), "SINT11": ("Fictício · shoppings", 88, 31000, 74),
             "EXEM11": ("Fictício · recebíveis", 9.7, 260000, 108), "DEMO11": ("Fictício · híbrido", 62, 40000, 79)}
    datas, d = [], hoje
    while len(datas) < n:
        if d.weekday() < 5:
            datas.append(d.isoformat())
        d -= dt.timedelta(days=1)
    datas.reverse()
    out, segs = {}, {}
    for t, (seg, base, sh, seed) in specs.items():
        rnd = random.Random(seed)
        c, drift, left, rows = base, 0, 0, []
        for d in datas:
            if left <= 0:
                drift, left = rnd.choice([-.0009, -.0003, 0, .0004, .0011]), rnd.randint(25, 65)
            left -= 1
            jump = .012 + rnd.random() * .015 if rnd.random() < .07 else 0
            o = c * (1 + rnd.gauss(0, .0025))
            cl = max(1, o * (1 + drift + rnd.gauss(0, .008) + jump))
            hi = max(o, cl) * (1 + abs(rnd.gauss(0, .0035)))
            lo = min(o, cl) * (1 - abs(rnd.gauss(0, .0035)))
            shares = sh * math.exp(rnd.gauss(0, .35)) * (2.6 if jump else 1)
            rows.append(dict(d=d, o=round(o, 2), h=round(hi, 2), l=round(lo, 2), c=round(cl, 2), v=round(shares * cl)))
            c = cl
        out[t], segs[t] = rows, seg
    return out, segs


# ---------------------------------------------------------------- indicadores
def sma(a, p):
    o, s = [], 0.0
    for i, x in enumerate(a):
        s += x
        if i >= p:
            s -= a[i - p]
        o.append(s / p if i >= p - 1 else None)
    return o


def ema(a, p):
    k, o, e = 2 / (p + 1), [], None
    for i, x in enumerate(a):
        if i < p - 1:
            o.append(None); continue
        e = sum(a[:p]) / p if e is None else x * k + e * (1 - k)
        o.append(e)
    return o


def wilder(x, p):
    o, v = [None] * len(x), None
    for i in range(len(x)):
        if i < p - 1:
            continue
        v = sum(x[i - p + 1:i + 1]) / p if v is None else (v * (p - 1) + x[i]) / p
        o[i] = v
    return o


def indicadores(rows, P):
    o = [r["o"] for r in rows]; h = [r["h"] for r in rows]; l = [r["l"] for r in rows]
    c = [r["c"] for r in rows]; fv = [r["v"] for r in rows]
    ma = ema if P["ma"] == "ema" else sma
    up = [0] + [max(c[i] - c[i - 1], 0) for i in range(1, len(c))]
    dn = [0] + [max(c[i - 1] - c[i], 0) for i in range(1, len(c))]
    wu, wd = wilder(up[1:], 14), wilder(dn[1:], 14)
    rsi = [None] + [None if u is None else (100 if d == 0 else 100 - 100 / (1 + u / d)) for u, d in zip(wu, wd)]
    tr = [h[i] - l[i] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(len(c))]
    lb = P["lookback"]
    res = [None if i < lb else max(h[i - lb:i]) for i in range(len(c))]
    return dict(o=o, h=h, l=l, c=c, fv=fv, f=ma(c, P["fast"]), s=ma(c, P["slow"]), rsi=rsi,
                atr=wilder(tr, 14), avg=sma(fv, 20), res=res)


def rompeu(I, i, P):
    if i < 1 or None in (I["res"][i], I["s"][i], I["f"][i], I["avg"][i - 1], I["atr"][i]):
        return None
    r = I["res"][i]
    chk = dict(liq=I["avg"][i - 1] >= P["minLiq"], px=I["c"][i] > r * (1 + P["brk"] / 100),
               vol=I["fv"][i] >= P["volMult"] * I["avg"][i - 1],
               tend=I["f"][i] > I["s"][i] and I["c"][i] > I["s"][i],
               rsi=(not P["rsiFilter"]) or (I["rsi"][i] is not None and P["rsiMin"] <= I["rsi"][i] <= P["rsiMax"]))
    chk["ok"] = all(chk.values())
    chk["nivel"] = r
    return chk


def sinal_em(I, i, P):
    """Sinal no fechamento do pregão i? Devolve (nível, índice do rompimento) ou None."""
    if P["mode"] == "rompimento":
        b = rompeu(I, i, P)
        return (b["nivel"], i) if b and b["ok"] else None
    tol = P["retestTol"] / 100
    for b in range(i - 1, max(i - P["retestWin"] - 1, 0), -1):
        k = rompeu(I, b, P)
        if not k or not k["ok"]:
            continue
        lv = k["nivel"]
        for j in range(b + 1, i):
            if I["c"][j] < lv * (1 - tol) or (I["l"][j] <= lv * (1 + tol) and I["c"][j] > lv):
                return None  # rompimento invalidado ou já retestado antes
        if I["l"][i] <= lv * (1 + tol) and I["c"][i] > lv:
            return lv, b
        return None
    return None


def aguardando_reteste(I, i, P):
    if P["mode"] != "reteste":
        return None
    tol = P["retestTol"] / 100
    for b in range(i, max(i - P["retestWin"], 0), -1):
        k = rompeu(I, b, P)
        if not k or not k["ok"]:
            continue
        lv = k["nivel"]
        if any(I["c"][j] < lv * (1 - tol) or (I["l"][j] <= lv * (1 + tol) and I["c"][j] > lv) for j in range(b + 1, i + 1)):
            return None
        return lv, b
    return None


def br(v, d=2):
    """Número no formato brasileiro: 1.234,56"""
    return f"{v:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ---------------------------------------------------------------- carteira
def nova_carteira(capital, inicio):
    return dict(versao=1, capital=capital, caixa=capital, inicio=inicio, ultimo=None, seq=0,
                posicoes=[], fechadas=[], pendentes=[], sinais=[], curva=[], eventos=[])


def evento(car, d, txt):
    car["eventos"].append(dict(d=d, ts=dt.datetime.now(BRT).isoformat(timespec="minutes"), txt=txt))
    car["eventos"] = car["eventos"][-400:]


def marca_sinal(car, sid, status, motivo, d):
    for s in car["sinais"]:
        if s["id"] == sid:
            s["status"] = status
            s.setdefault("trilha", []).append(dict(d=d, status=status, motivo=motivo))


def fechar(car, pos, px, d, motivo, P):
    fee = P["fee"] / 100
    taxa = pos["qtd"] * px * fee + P["broker"]
    car["caixa"] += pos["qtd"] * px - taxa
    pnl = pos["qtd"] * (px - pos["entrada"]) - pos["custo_entrada"] - taxa
    f = dict(pos, saida_data=d, saida=round(px, 4), custo_saida=round(taxa, 4), resultado=round(pnl, 2),
             resultado_pct=round(pnl / (pos["qtd"] * pos["entrada"]), 5), R=round(pnl / pos["risco"], 3) if pos["risco"] else 0,
             motivo=motivo)
    car["fechadas"].append(f)
    car["posicoes"].remove(pos)
    marca_sinal(car, pos["sinal"], "encerrado", f"{motivo}: {'+' if (pnl)>0 else ''}{br(pnl)}", d)
    evento(car, d, f"Venda de {pos['qtd']} {pos['t']} a {br(px)} ({motivo}). Resultado R$ {'+' if (pnl)>0 else ''}{br(pnl)}")


def pregao(car, d, comp, ind, idx, P, entradas=True, log=True):
    fee, slip = P["fee"] / 100, P["slip"] / 100
    cap = car["capital"]
    bar = lambda t: comp[t][idx[t][d]] if t in idx and d in idx[t] else None
    mes = d[:7]
    perda_mes = sum(f["resultado"] for f in car["fechadas"] if f["saida_data"][:7] == mes)
    # 1) entradas pendentes, na abertura
    for p in list(car["pendentes"]):
        b = bar(p["t"])
        if not b:
            continue
        car["pendentes"].remove(p)
        motivo = None
        if not entradas:
            motivo = "robô pausado"
        elif b["o"] > p["max_entrada"]:
            motivo = f"abertura {br(b['o'])} acima do máximo {br(p['max_entrada'])}"
        elif b["o"] * (1 + slip) <= p["stop"]:
            motivo = "abertura abaixo do stop"
        elif perda_mes <= -cap * P["monthLossPct"] / 100:
            motivo = "limite de perda mensal atingido"
        if not motivo:
            e = b["o"] * (1 + slip); r = e - p["stop"]
            risco_aberto = sum(x["qtd"] * max(0, x["entrada"] - x["stop"]) for x in car["posicoes"])
            q = min(math.floor(cap * P["riskPct"] / 100 / r),
                    math.floor((cap * P["totalRiskPct"] / 100 - risco_aberto) / r),
                    math.floor((car["caixa"] - P["broker"]) / (e * (1 + fee))))
            if q < 1:
                motivo = "sem espaço de risco ou caixa"
        if motivo:
            if log:
                marca_sinal(car, p["sinal"], "não executado", motivo, d)
            continue
        car["seq"] += 1
        custo = q * e * fee + P["broker"]
        car["caixa"] -= q * e + custo
        pos = dict(id=f"op{car['seq']}", t=p["t"], sinal=p["sinal"], entrada_data=d, entrada=round(e, 4), qtd=q,
                   stop=p["stop"], alvo=round(e + P["rr"] * r, 2), custo_entrada=round(custo, 4), risco=round(q * r, 2), pregoes=0)
        car["posicoes"].append(pos)
        if log:
            marca_sinal(car, p["sinal"], "executado", f"{q} cotas a {br(e)}", d)
            evento(car, d, f"Compra de {q} {p['t']} a {br(e)} (stop {br(pos['stop'])}, alvo {br(pos['alvo'])})")
    # 2) saídas
    for pos in list(car["posicoes"]):
        b = bar(pos["t"])
        if not b:
            continue
        pos["pregoes"] += 1
        if pos["entrada_data"] < d and b["o"] <= pos["stop"]:
            fechar(car, pos, b["o"] * (1 - slip), d, "Gap abaixo do stop", P)
        elif b["l"] <= pos["stop"]:
            fechar(car, pos, pos["stop"] * (1 - slip), d, "Stop", P)
        elif b["h"] >= pos["alvo"]:
            fechar(car, pos, pos["alvo"], d, "Alvo", P)
        elif pos["pregoes"] >= P["maxHold"]:
            fechar(car, pos, b["c"] * (1 - slip), d, f"Tempo máximo ({P['maxHold']} pregões)", P)
    # 3) sinais no fechamento
    if entradas:
        ocupados = {x["t"] for x in car["posicoes"]} | {x["t"] for x in car["pendentes"]}
        for t in ind:
            if t in ocupados or d not in idx[t]:
                continue
            i = idx[t][d]; I = ind[t]
            s = sinal_em(I, i, P)
            if not s:
                continue
            lv, bi = s
            stop = round(lv - P["stopAtr"] * I["atr"][i], 2); ref = I["c"][i]
            if ref <= stop:
                continue
            sid = f"{t}_{d}"
            sig = dict(id=sid, t=t, data=d, rompimento=comp[t][bi]["d"], nivel=round(lv, 2), ref=round(ref, 2),
                       stop=stop, alvo=round(ref + P["rr"] * (ref - stop), 2),
                       max_entrada=round(ref * (1 + P["maxChase"] / 100), 2),
                       volume_x=round(I["fv"][bi] / I["avg"][bi - 1], 2), rsi=round(I["rsi"][i] or 0, 1),
                       mm_rapida=round(I["f"][i], 2), mm_lenta=round(I["s"][i], 2), liq=round(I["avg"][i]),
                       status="aguardando abertura", trilha=[dict(d=d, status="gerado", motivo="fechamento do pregão")])
            car["pendentes"].append(dict(t=t, sinal=sid, stop=stop, max_entrada=sig["max_entrada"]))
            if log:
                car["sinais"].append(sig)
                evento(car, d, f"Sinal em {t}: entrada na próxima abertura até {br(sig['max_entrada'])}, stop {br(stop)}")
            else:
                car.setdefault("_sinais_bt", []).append(sig)
    # 4) patrimônio no fechamento
    pat = car["caixa"] + sum(x["qtd"] * (bar(x["t"]) or {"c": x["entrada"]})["c"] for x in car["posicoes"])
    car["curva"].append([d, round(pat, 2)])
    car["ultimo"] = d


# ---------------------------------------------------------------- métricas
def metricas(fechadas, capital, curva=None):
    n = len(fechadas)
    g = [f["resultado"] for f in fechadas if f["resultado"] > 0]
    p = [f["resultado"] for f in fechadas if f["resultado"] <= 0]
    eq, pk, dd, seq, mseq = capital, capital, 0, 0, 0
    for f in sorted(fechadas, key=lambda x: x["saida_data"]):
        eq += f["resultado"]; pk = max(pk, eq); dd = max(dd, (pk - eq) / pk)
        seq = seq + 1 if f["resultado"] <= 0 else 0; mseq = max(mseq, seq)
    if curva:
        pk = curva[0][1]
        for _, v in curva:
            pk = max(pk, v); dd = max(dd, (pk - v) / pk)
    liq = sum(g) + sum(p)
    return dict(n=n, acerto=len(g) / n if n else 0, ganho_medio=sum(g) / len(g) if g else 0,
                perda_media=sum(p) / len(p) if p else 0,
                payoff=(sum(g) / len(g)) / abs(sum(p) / len(p)) if g and p and sum(p) else 0,
                expectativa=liq / n if n else 0, profit_factor=sum(g) / abs(sum(p)) if p and sum(p) else (99 if g else 0),
                drawdown=dd, seq_perdas=mseq, custos=sum(f["custo_entrada"] + f["custo_saida"] for f in fechadas),
                liquido=liq, retorno=liq / capital, media_R=sum(f["R"] for f in fechadas) / n if n else 0)


def ir_mensal(fechadas, aliq):
    m = {}
    for f in fechadas:
        m[f["saida_data"][:7]] = m.get(f["saida_data"][:7], 0) + f["resultado"]
    out, carry = [], 0
    for k in sorted(m):
        base = m[k] + carry
        out.append(dict(mes=k, resultado=round(m[k], 2), ir=round(base * aliq / 100, 2) if base > 0 else 0,
                        prejuizo_acumulado=round(min(base, 0), 2)))
        carry = min(base, 0)
    return out


def backtest(comp, ind, idx, datas, P, capital):
    aquec = max(P["slow"], P["lookback"], 21) + 5
    ds = [d for d in datas if all(t not in idx or d not in idx[t] or idx[t][d] >= aquec for t in idx)]
    if len(ds) < 40:
        return None
    car = nova_carteira(capital, ds[0])
    for d in ds:
        pregao(car, d, comp, ind, idx, P, entradas=True, log=False)
    corte = ds[int(len(ds) * .7)]
    f = car["fechadas"]
    bh, base = [], {t: comp[t][idx[t][ds[0]]]["c"] for t in idx if ds[0] in idx[t]}
    ult = dict(base)
    for d in ds:
        for t in base:
            if d in idx[t]:
                ult[t] = comp[t][idx[t][d]]["c"]
        bh.append([d, round(capital * sum(ult[t] / base[t] for t in base) / len(base), 2)])
    return dict(inicio=ds[0], fim=ds[-1], corte=corte, pregoes=len(ds),
                tudo=metricas(f, capital, car["curva"]),
                desenvolvimento=metricas([x for x in f if x["entrada_data"] < corte], capital),
                teste=metricas([x for x in f if x["entrada_data"] >= corte], capital),
                curva=car["curva"][::max(1, len(car["curva"]) // 260)] + [car["curva"][-1]],
                comprar_segurar=bh[::max(1, len(bh) // 260)] + [bh[-1]],
                por_ativo={t: metricas([x for x in f if x["t"] == t], capital) for t in sorted(ind)},
                operacoes=f[-80:][::-1])


# ---------------------------------------------------------------- execução
def dias_uteis(a, b):
    a, b, n = dt.date.fromisoformat(a), dt.date.fromisoformat(b), 0
    while a < b:
        a += dt.timedelta(days=1); n += a.weekday() < 5
    return n


def ler(p, padrao=None):
    try:
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return padrao


def gravar(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sintetico", action="store_true", help="usa preços inventados (teste)")
    ap.add_argument("--inicio-pregoes-atras", type=int, default=0, help="só com --sintetico: começa a carteira N pregões atrás")
    ap.add_argument("--agora", help="só para teste: data/hora ISO no fuso de Brasília")
    a = ap.parse_args()

    cfg = ler(ARQ_CFG, {}) or {}
    P = {**PADRAO, **(cfg.get("parametros") or {})}
    capital = float(cfg.get("capital", 5000))
    ativos = cfg.get("ativos") or ATIVOS
    agora = dt.datetime.fromisoformat(a.agora).replace(tzinfo=BRT) if a.agora else dt.datetime.now(BRT)
    hoje = agora.date().isoformat()

    if a.sintetico:
        brutos, ativos = sintetico(340, agora.date())
    else:
        brutos = baixar(list(ativos))
    if not brutos:
        raise SystemExit("Nenhuma cotação baixada; nada foi alterado.")

    encerrado = lambda d: d < hoje or (d == hoje and agora.time() >= FECHAMENTO)
    comp = {t: [r for r in rows if encerrado(r["d"])] for t, rows in brutos.items()}
    aquec = max(P["slow"], P["lookback"], 21) + 10
    ind = {t: indicadores(rows, P) for t, rows in comp.items() if len(rows) >= aquec}
    idx = {t: {r["d"]: i for i, r in enumerate(rows)} for t, rows in comp.items() if t in ind}
    datas = sorted({r["d"] for t in ind for r in comp[t]})

    car = ler(ARQ_CAR)
    if not car or cfg.get("reiniciar"):
        k = a.inicio_pregoes_atras if a.sintetico else 0
        inicio = datas[-1 - k] if datas else hoje
        car = nova_carteira(capital, inicio)
        car["ultimo"] = datas[datas.index(inicio) - 1] if inicio in datas and datas.index(inicio) else None
        evento(car, inicio, f"Carteira demo iniciada com R$ {capital:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        if cfg.get("reiniciar"):
            cfg["reiniciar"] = False
            gravar(ARQ_CFG, cfg)

    pausado = bool(cfg.get("pausado"))
    if car.get("pausado", False) != pausado:
        evento(car, hoje, "Robô pausado pelo usuário: sem compras novas" if pausado else "Robô retomado: volta a comprar nos próximos sinais")
        car["pausado"] = pausado
    for d in datas:
        if car["ultimo"] and d <= car["ultimo"]:
            continue
        if d < car["inicio"]:
            continue
        pregao(car, d, comp, ind, idx, P, entradas=not pausado)
    if pausado and car["pendentes"]:
        for p in car["pendentes"]:
            marca_sinal(car, p["sinal"], "não executado", "robô pausado", car["ultimo"] or hoje)
        car["pendentes"] = []

    # preço mais recente (inclui o candle do dia em andamento)
    ultimo_px = {t: rows[-1] for t, rows in brutos.items() if rows}
    if cfg.get("zerar"):
        for pos in list(car["posicoes"]):
            r = ultimo_px.get(pos["t"])
            if r:
                fechar(car, pos, r["c"] * (1 - P["slip"] / 100), r["d"], "Vendido ao pausar", P)
        cfg["zerar"] = False
        gravar(ARQ_CFG, cfg)
    car["sinais"] = car["sinais"][-300:]
    car.pop("_sinais_bt", None)
    gravar(ARQ_CAR, car)

    # ------------------------------------------------ painel do site
    def preco(t):
        return ultimo_px[t]["c"] if t in ultimo_px else None

    posicoes = []
    for x in car["posicoes"]:
        px = preco(x["t"]) or x["entrada"]
        posicoes.append(dict(x, ultimo=round(px, 2), resultado=round(x["qtd"] * (px - x["entrada"]) - x["custo_entrada"], 2)))
    pat = car["caixa"] + sum(p["qtd"] * p["ultimo"] for p in posicoes)

    def variacao(n):
        c = car["curva"]
        if not c:
            return None
        ref = c[-n - 1][1] if len(c) > n else capital
        return dict(valor=round(pat - ref, 2), pct=(pat - ref) / ref)

    cot, radar, graf = [], [], {}
    for t in sorted(set(ativos) | set(brutos)):
        rows = brutos.get(t) or []
        seg = ativos.get(t, "—") if isinstance(ativos, dict) else "—"
        if not rows:
            radar.append(dict(t=t, seg=seg, status="sem_dados")); continue
        last = rows[-1]; prev = rows[-2]["c"] if len(rows) > 1 else last["o"]
        cot.append(dict(t=t, seg=seg, preco=last["c"], var=last["c"] / prev - 1, data=last["d"],
                        parcial=not encerrado(last["d"]), maxima=last["h"], minima=last["l"]))
        if t not in ind:
            radar.append(dict(t=t, seg=seg, status="curto")); continue
        I, n = ind[t], len(comp[t]); i = n - 1
        item = dict(t=t, seg=seg, fech=I["c"][i], mm_rapida=I["f"][i], mm_lenta=I["s"][i], rsi=I["rsi"][i],
                    resist=I["res"][i], liq=I["avg"][i], atr=I["atr"][i])
        if dias_uteis(comp[t][-1]["d"], hoje) > P["staleDays"]:
            st = "desatualizado"
        elif not (I["avg"][i] or 0) >= P["minLiq"]:
            st = "iliquido"
        elif any(p["t"] == t for p in car["pendentes"]):
            st = "sinal"
        elif any(p["t"] == t for p in car["posicoes"]):
            st = "posicionado"
        elif aguardando_reteste(I, i, P):
            st = "reteste"; item["nivel"] = aguardando_reteste(I, i, P)[0]
        elif I["res"][i] and I["c"][i] >= I["res"][i] * .98 and I["f"][i] > I["s"][i]:
            st = "perto"
        else:
            st = "aguardar"
        item["status"] = st
        b = rompeu(I, i, P) or {}
        item["checagem"] = {k: bool(b.get(k)) for k in ("px", "vol", "tend", "liq")}
        radar.append(item)
        k0 = max(0, n - 120)
        graf[t] = [[r["d"], r["o"], r["h"], r["l"], r["c"], round(r["v"]),
                    None if I["f"][j] is None else round(I["f"][j], 3), None if I["s"][j] is None else round(I["s"][j], 3)]
                   for j, r in enumerate(comp[t][k0:], start=k0)]
        if not encerrado(last["d"]):
            graf[t].append([last["d"], last["o"], last["h"], last["l"], last["c"], round(last["v"]), None, None])

    estado = dict(
        gerado_em=agora.isoformat(timespec="minutes"), sintetico=a.sintetico,
        fonte="Preços inventados para teste" if a.sintetico else "Yahoo Finance (atraso de cerca de 15 minutos)",
        robo=dict(pausado=pausado, inicio=car["inicio"], ultimo_pregao=car["ultimo"]),
        parametros=P, capital=capital,
        carteira=dict(caixa=round(car["caixa"], 2), patrimonio=round(pat, 2), resultado=round(pat - capital, 2),
                      resultado_pct=(pat - capital) / capital, semana=variacao(5), mes=variacao(21),
                      posicoes=posicoes, fechadas=car["fechadas"][::-1], curva=car["curva"],
                      metricas=metricas(car["fechadas"], capital, car["curva"]),
                      ir=ir_mensal(car["fechadas"], P["irRate"])),
        sinais=car["sinais"][::-1][:120], eventos=car["eventos"][::-1][:60],
        cotacoes=cot, radar=radar, graficos=graf,
        backtest=backtest(comp, ind, idx, datas, P, capital))
    gravar(ARQ_EST, estado)
    print(f"OK: patrimônio R$ {br(pat)}, {len(posicoes)} posição(ões), último pregão processado {car['ultimo']}")


if __name__ == "__main__":
    main()
