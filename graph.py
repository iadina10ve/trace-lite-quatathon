"""Граф переводов: данные для «паутины» (vis-network, физика в браузере) и выборки по нему."""
from __future__ import annotations

import json
from pathlib import Path

import networkx as nx
import pandas as pd

from scoring import HIGH_FROM, TITLES, WATCH_FROM

MAX_NODES = 80
STATIC = Path(__file__).resolve().parent / "static"
VIS_JS = STATIC / "vis-network.min.js"
TEMPLATE_FILE = STATIC / "graph.html"
TEMPLATE_VERSION = 4  # должна совпадать с меткой в static/graph.html
RISK = {"high": "#EF4444", "mid": "#F59E0B", "low": "#7C93B3"}
COMMUNITY = ["#38BDF8", "#A78BFA", "#2DD4BF", "#F472B6", "#A3E635", "#94A3B8"]


def build(df: pd.DataFrame) -> nx.DiGraph:
    """Счета — узлы, переводы между парой счетов объединены в одно ребро."""
    g = nx.DiGraph()
    valid = df[(df["sender_account"] != "") & (df["receiver_account"] != "")]
    for r in valid.itertuples():
        a, b = r.sender_account, r.receiver_account
        amount = 0 if pd.isna(r.amount) else float(r.amount)
        if not g.has_edge(a, b):
            g.add_edge(a, b, n=0, total=0.0, score=0)
        e = g[a][b]
        e["n"] += 1
        e["total"] += amount
        e["score"] = max(e["score"], int(r.risk_score))
        for node in (a, b):
            g.nodes[node]["score"] = max(g.nodes[node].get("score", 0), int(r.risk_score))
    return g


def neighborhood(g: nx.DiGraph, center: str, hops: int) -> tuple[nx.DiGraph, int]:
    """Соседи на 1–2 шага в обе стороны. Возвращает подграф и число скрытых узлов."""
    if center not in g:
        return nx.DiGraph(), 0
    dist = nx.single_source_shortest_path_length(g.to_undirected(as_view=True), center, cutoff=hops)
    ranked = sorted(dist, key=lambda x: (dist[x], -g.nodes[x]["score"], -g.degree(x), x))
    return g.subgraph(ranked[:MAX_NODES]).copy(), max(0, len(ranked) - MAX_NODES)


def communities(g: nx.DiGraph) -> dict[str, int]:
    if g.number_of_nodes() == 0:
        return {}
    und = nx.Graph()
    und.add_nodes_from(g.nodes)
    for a, b, d in g.edges(data=True):
        und.add_edge(a, b, weight=d["n"] + und.get_edge_data(a, b, {}).get("weight", 0))
    found = sorted(nx.community.louvain_communities(und, seed=7), key=len, reverse=True)
    return {node: i for i, group in enumerate(found) for node in group}


def _tone(score: int, relay: bool) -> str:
    if score >= HIGH_FROM or relay:
        return "high"
    return "mid" if score >= WATCH_FROM else "low"


def _money(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def _top(rows: pd.DataFrame) -> tuple[pd.Series, str, str]:
    """Самая рискованная операция набора: строка, время и одна главная причина."""
    top = rows.loc[rows["risk_score"].idxmax()]
    when = "нет данных" if pd.isna(top["timestamp"]) else f"{top['timestamp']:%d.%m %H:%M}"
    main = next((f"{TITLES[c]}: {text}" for c, v, text in top["parts"] if v > 0), "сигналов нет")
    main = main.replace(f"{TITLES['chain']}: {TITLES['chain']}: ", f"{TITLES['chain']}: ")
    head, _, rest = main.partition(": ")
    if rest.startswith(head.split()[0]):  # «Веер-рассылка: Веер: …» → без повтора
        main = rest
    return top, when, main


def payload(g: nx.DiGraph, df: pd.DataFrame, cases: pd.DataFrame,
            group: dict | None = None) -> dict:
    """Узлы, рёбра и дела для отрисовки. Только счета и операции из g."""
    ops = df[(df["sender_account"] != "") & (df["receiver_account"] != "")]
    ops = ops[ops["sender_account"].isin(list(g.nodes)) & ops["receiver_account"].isin(list(g.nodes))]
    pairs = {(a, b) for a, b in g.edges}
    ops = ops[[(a, b) in pairs for a, b in zip(ops["sender_account"], ops["receiver_account"])]]
    is_relay = ops["signals"].str.split(",").apply(lambda x: "relay" in x)

    edges, edge_id, hot_nodes = [], {}, {}
    for (a, b), rows in ops.groupby(["sender_account", "receiver_account"], sort=True):
        top, when, main = _top(rows)
        relay = bool(is_relay[rows.index].any())
        tone = _tone(int(top["risk_score"]), relay)
        eid = f"e{len(edges)}"
        edge_id[(a, b)] = eid
        for node in (a, b):
            hot_nodes[node] = hot_nodes.get(node, False) or relay
        edges.append({"id": eid, "from": a, "to": b, "tone": tone, "two_way": (b, a) in pairs,
                      "title": f"{a} → {b}",
                      "tip": [["risk_score", int(top["risk_score"])],
                              ["Сумма", f"{_money(rows['amount'].sum())} (переводов: {len(rows)})"],
                              ["Время", when], ["Причина", main]]})

    nodes = []
    for name in sorted(g.nodes):
        rows = ops[(ops["sender_account"] == name) | (ops["receiver_account"] == name)]
        if rows.empty:
            continue
        top, when, main = _top(rows)
        score = int(top["risk_score"])
        sent = rows.loc[rows["sender_account"] == name, "amount"].sum()
        got = rows.loc[rows["receiver_account"] == name, "amount"].sum()
        nodes.append({"id": name, "score": score, "tone": _tone(score, hot_nodes.get(name, False)),
                      "degree": int(g.degree(name)),
                      "fill": COMMUNITY[group[name] % len(COMMUNITY)] if group else None,
                      "title": name,
                      "tip": [["risk_score", score],
                              ["Сумма", f"отправил {_money(sent)}, получил {_money(got)}"],
                              ["Время", when], ["Причина", main]]})

    shown = []
    for case in cases.itertuples():
        rows = df[df["case_id"] == case.case_id]
        links = [(a, b) for a, b in zip(rows["sender_account"], rows["receiver_account"]) if a and b]
        ids = [edge_id[x] for x in links if x in edge_id]
        if links and len(ids) == len(links):  # дело целиком есть на этом графе
            shown.append({"id": case.case_id, "score": int(case.score), "title": case.title,
                          "nodes": sorted({x for link in links for x in link}), "edges": sorted(set(ids))})
    return {"nodes": nodes, "edges": edges, "cases": shown}


def html(data: dict, colors: dict, center: str | None = None, focus: str | None = None,
         height: int = 680) -> str:
    """Самодостаточная страница графа: библиотека встроена, интернет не нужен."""
    for path in (TEMPLATE_FILE, VIS_JS):
        if not path.is_file():
            raise RuntimeError(f"Нет файла static/{path.name}. Распакуйте проект целиком.")
    template = TEMPLATE_FILE.read_text(encoding="utf-8")
    if f'content="trace-graph-{TEMPLATE_VERSION}"' not in template:
        raise RuntimeError("static/graph.html от другой версии проекта. Замените всю папку static.")
    data = dict(data, colors=colors, risk=RISK, center=center, focus=focus)
    # «<» экранируется, чтобы значения из CSV не могли закрыть тег <script>.
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return (template.replace("__HEIGHT__", str(height - 4))
            .replace("__VIS__", VIS_JS.read_text(encoding="utf-8"))
            .replace("__DATA__", blob))
