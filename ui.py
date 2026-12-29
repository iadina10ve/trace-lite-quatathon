"""Оформление: палитры, HTML-блоки и отчёт по счёту. Всё из данных экранируется."""
from __future__ import annotations

from html import escape

import pandas as pd

from scoring import CONTEXT_POINTS, INNOCENT, OUTLIER_NOTE, TITLES, level_for

DARK = dict(bg="#0F1826", surface="#172335", line="#2B3C56", text="#E8EEF7", muted="#A3B4CC",
            high="#FF6B6B", mid="#F2B544", low="#5CC8B8", link="#7AB8FF", edge="#4A5F80")
CONTRAST = dict(bg="#000000", surface="#000000", line="#FFFFFF", text="#FFFFFF", muted="#E6E6E6",
                high="#FF8080", mid="#FFD500", low="#4DFFD2", link="#8CCBFF", edge="#9A9A9A")
CLS = {"Высокий": "high", "Средний": "mid", "Низкий": "low"}


def css(c: dict) -> str:
    v = ";".join(f"--{k}:{val}" for k, val in c.items())
    return f"""<style>
:root{{{v}}}
.stApp,[data-testid="stSidebar"]>div{{background:var(--bg);color:var(--text)}}
[data-testid="stSidebar"]{{border-right:1px solid var(--line)}}
[data-testid="stHeader"]{{background:transparent}}
.block-container{{padding-top:2.2rem;max-width:1400px}}
.stApp p,.stApp label,.stApp li,.stApp h1,.stApp h2,.stApp h3,.stApp h4{{color:var(--text)}}
[data-testid="stCaptionContainer"] p{{color:var(--muted)}}
.brief{{border-left:6px solid var(--high);padding:.2rem 0 .2rem 1.1rem;margin:.4rem 0 1.2rem}}
.brief.calm{{border-color:var(--low)}}
.brief h2{{font-size:2.1rem;line-height:1.2;margin:0;padding:0;font-weight:700}}
.brief p{{margin:.35rem 0 0;color:var(--muted)!important}}
.score{{display:inline-block;flex:0 0 auto;min-width:2.6rem;text-align:center;font-weight:700;border-radius:8px;
 padding:.05rem .45rem;font-variant-numeric:tabular-nums;color:#0B1220;white-space:nowrap;word-break:keep-all;
 box-shadow:0 4px 14px rgba(0,0,0,.3)}}
.score.high{{background:var(--high)}} .score.mid{{background:var(--mid)}} .score.low{{background:var(--low)}}
.head{{display:flex;gap:.8rem;align-items:center;margin-bottom:.6rem}}
.head .score{{font-size:2rem;padding:.2rem .7rem}}
.head b{{font-size:1.35rem;display:block}} .head span.sub{{color:var(--muted)}}
.trail{{list-style:none;margin:0 0 1rem;padding:0}}
.trail li{{position:relative;margin:0!important;padding:.45rem 0 .45rem 1.6rem;border-left:2px solid var(--line);
 display:grid;grid-template-columns:7.5rem 1fr 7.5rem minmax(3rem,max-content);gap:.6rem;align-items:center}}
.trail li::before{{content:"";position:absolute;left:-7px;top:calc(50% - 6px);width:12px;height:12px;
 border-radius:50%;background:var(--bg);border:3px solid var(--line)}}
.trail li.high::before{{border-color:var(--high)}} .trail li.mid::before{{border-color:var(--mid)}}
.trail .t{{color:var(--muted);font-variant-numeric:tabular-nums}}
.trail .amt{{text-align:right;font-weight:700;font-variant-numeric:tabular-nums}}
.factor{{display:grid;grid-template-columns:3.4rem 1fr;gap:.6rem;margin:.5rem 0}}
.factor .pts{{font-weight:700;text-align:right;font-variant-numeric:tabular-nums}}
.factor .bar{{height:5px;background:var(--link);border-radius:2px;margin-top:.25rem}}
.factor .name{{font-weight:700}} .factor .why{{color:var(--muted)}}
.note{{background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:.9rem 1.1rem;margin:.6rem 0}}
.note h4{{margin:0 0 .4rem;padding:0;font-size:1rem}} .note ul{{margin:0;padding-left:1.1rem}}
.facts{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.2rem 1.4rem}}
.facts div{{border-top:1px solid var(--line);padding:.45rem 0}}
.facts small{{display:block;color:var(--muted)}} .facts b{{font-size:1.15rem}}
div.stButton>button{{justify-content:flex-start;text-align:left}}
[data-testid^="stBaseButton"],[data-testid="stSidebar"] section,[data-baseweb="select"]>div,[data-testid="stTextInput"] div[data-baseweb]{{
 border-radius:10px!important;transition:transform .2s ease,box-shadow .2s ease,border-color .2s ease,background-color .2s ease!important}}
[data-testid^="stBaseButton"]:hover:not(:disabled){{transform:translateY(-1px);box-shadow:0 8px 20px rgba(0,0,0,.35);border-color:var(--link)!important}}
[data-testid^="stBaseButton"]:active:not(:disabled){{transform:translateY(0);box-shadow:none}}
[data-testid^="stBaseButton-segmented_control"]{{border-radius:10px!important;margin-right:4px}}
[data-testid^="stBaseButton"] p{{white-space:normal}}
.note,.facts div,.trail li,.factor{{transition:transform .2s ease,box-shadow .2s ease,background-color .2s ease,border-color .2s ease}}
.note{{border-radius:14px;box-shadow:0 8px 24px rgba(0,0,0,.22);padding:1.1rem 1.25rem;margin:.9rem 0}}
.note:hover{{border-color:var(--link);box-shadow:0 12px 30px rgba(0,0,0,.35)}}
.trail li{{border-radius:0 10px 10px 0;padding-right:.5rem}}
.trail li:hover,.factor:hover{{background:var(--surface)}}
.factor{{border-radius:10px;padding:.35rem .5rem}}
.facts div:hover{{border-color:var(--link)}}
.head .score{{border-radius:12px;min-width:4.2rem;line-height:1.35}}
[data-testid="stIFrame"],iframe{{border-radius:14px}}
*:focus-visible{{outline:3px solid var(--link)!important;outline-offset:2px}}
@media(max-width:700px){{.trail li{{grid-template-columns:1fr auto}}.brief h2{{font-size:1.5rem}}}}
@media(prefers-reduced-motion:reduce){{*{{transition:none!important;animation:none!important}}}}
</style>"""


def money(x) -> str:
    return "нет данных" if x is None or pd.isna(x) else f"{x:,.0f}".replace(",", " ")


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} {few}"
    return f"{n} {many}"


def badge(score: int) -> str:
    return f'<span class="score {CLS[level_for(score)]}">{int(score)}</span>'


def head(score: int, title: str, sub: str) -> str:
    return (f'<div class="head">{badge(score)}<div><b>{escape(title)}</b>'
            f'<span class="sub">{escape(sub)}</span></div></div>')


def trail(rows: pd.DataFrame) -> str:
    items = []
    for r in rows.sort_values("timestamp").itertuples():
        when = "без времени" if pd.isna(r.timestamp) else f"{r.timestamp:%d.%m %H:%M}"
        items.append(
            f'<li class="{CLS[level_for(r.risk_score)]}" title="{escape(r.transaction_id)}">'
            f'<span class="t">{when}</span><span>{escape(r.sender_account)} → {escape(r.receiver_account)}</span>'
            f'<span class="amt">{money(r.amount)}</span>{badge(r.risk_score)}</li>')
    return f'<ul class="trail">{"".join(items)}</ul>'


def factors(parts: list) -> str:
    if not parts:
        return "<p>Поведенческих и контекстных сигналов не найдено: 0 баллов.</p>"
    out = []
    for code, points, text in parts:
        bar = f'<div class="bar" style="width:{min(abs(points), 100)}%"></div>' if points > 0 else ""
        out.append(f'<div class="factor"><div class="pts">{points:+d}</div><div>'
                   f'<span class="name">{escape(TITLES[code])}</span><br>'
                   f'<span class="why">{escape(text)}</span>{bar}</div></div>')
    return "".join(out)


def arithmetic(row) -> str:
    """Как из raw_score и discount получился итог."""
    raw, discount, final = int(row["raw_score"]), int(row["discount"]), int(row["final_score"])
    text = f"raw_score {raw} − discount {discount} → final_score {final}"
    if raw - discount < 0:
        text += " (оценка не бывает ниже 0, это не сбой расчёта)"
    elif raw - discount > 100:
        text += " (оценка не бывает выше 100)"
    return text


def outlier_note() -> str:
    return f'<div class="note"><h4>Ручной контроль суммы</h4><p>{escape(OUTLIER_NOTE)}.</p></div>'


def _explanations(codes) -> list[tuple[str, str, str]]:
    keys = [c for c in INNOCENT if c in codes]
    if any(c in CONTEXT_POINTS for c in codes):
        keys.append("context")
    return [(TITLES.get(k, "Контекст"), *INNOCENT[k]) for k in keys]


def not_a_verdict(codes) -> str:
    rows = _explanations(codes)
    if not rows:
        body = "<p>Сигналов нет. Это не гарантия, что операция в порядке: правила видят не всё.</p>"
    else:
        body = "<ul>" + "".join(
            f"<li><b>{escape(t)}</b>: возможно, это {escape(why)}. Проверьте: {escape(check)}.</li>"
            for t, why, check in rows) + "</ul>"
    return f'<div class="note"><h4>Почему это не приговор</h4>{body}</div>'


def facts(pairs: list[tuple[str, str]]) -> str:
    return '<div class="facts">' + "".join(
        f"<div><small>{escape(k)}</small><b>{escape(str(v))}</b></div>" for k, v in pairs) + "</div>"


def profile_facts(p: dict) -> list[tuple[str, str]]:
    age = "нет данных" if p["age_days"] is None else f"{p['age_days']} дн."
    period = "нет данных" if pd.isna(p["first"]) else f"{p['first']:%d.%m} – {p['last']:%d.%m.%Y}"
    return [
        ("Возраст счёта (из исходящих)", age), ("Активность", period),
        ("Отправлено", f"{p['sent_n']} на {money(p['sent_sum'])}"),
        ("Получено", f"{p['got_n']} на {money(p['got_sum'])}"),
        ("Обычный перевод (медиана)", money(p["usual_out"])),
        ("Получателей / отправителей", f"{p['receivers']} / {p['senders']}"),
        ("Каналы", ", ".join(p["channels"]) or "нет данных"),
        ("Города", ", ".join(p["cities"]) or "нет данных"),
        ("Максимальная оценка", p["max_score"]),
        ("Дела", ", ".join(p["cases"]) or "нет"),
        ("Метки исключений", ", ".join(p["flags"]) or "нет"),
    ]


def account_report(p: dict, rows: pd.DataFrame, decisions: dict, threshold: int) -> str:
    """Самодостаточный HTML-отчёт; печатается в PDF из браузера."""
    body = "".join(
        f"<tr><td>{escape(r.transaction_id)}</td><td>{'' if pd.isna(r.timestamp) else r.timestamp}</td>"
        f"<td>{escape(r.sender_account)} → {escape(r.receiver_account)}</td><td>{money(r.amount)}</td>"
        f"<td>{r.risk_score}</td><td>{escape(r.reasons)}</td></tr>"
        for r in rows.sort_values(["risk_score", "timestamp"], ascending=[False, True]).itertuples())
    notes = "".join(f"<li>{escape(k)}: {escape(v[0])}. {escape(v[1])}</li>"
                    for k, v in decisions.items() if k in p["cases"])
    codes = {c for parts in rows["parts"] for c, _, _ in parts}
    innocent = "".join(f"<li><b>{escape(t)}</b>: {escape(w)}. Проверить: {escape(ch)}.</li>"
                       for t, w, ch in _explanations(codes))
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8"><title>Счёт {escape(p['account'])}</title>
<style>body{{font:14px/1.45 system-ui,sans-serif;color:#111;margin:32px}}table{{border-collapse:collapse;width:100%}}
td,th{{border:1px solid #bbb;padding:4px 6px;text-align:left;vertical-align:top}}.facts{{display:grid;grid-template-columns:1fr 1fr}}
.facts small{{display:block;color:#555}}.facts div{{padding:4px 0}}</style>
<h1>Отчёт по счёту {escape(p['account'])}</h1>
<p>Подсказка для аналитика, а не вывод о нарушении. Порог очереди: {threshold}.</p>
{facts(profile_facts(p))}
<h2>Решения аналитика в этой сессии</h2><ul>{notes or '<li>Не записаны</li>'}</ul>
<h2>Возможные законные объяснения</h2><ul>{innocent or '<li>Сигналов нет</li>'}</ul>
<h2>Операции</h2><table><tr><th>ID</th><th>Время</th><th>Перевод</th><th>Сумма</th><th>Оценка</th><th>Причины</th></tr>{body}</table></html>"""


def safe_csv(df: pd.DataFrame) -> bytes:
    """CSV для открытия в Excel: значения, похожие на формулы, экранируются."""
    out = df.copy()
    for col in out.columns:
        if not pd.api.types.is_numeric_dtype(out[col]) and not pd.api.types.is_datetime64_any_dtype(out[col]):
            out[col] = out[col].astype(str).map(lambda v: "'" + v if v.startswith(("=", "+", "-", "@")) else v)
    return out.to_csv(index=False).encode("utf-8-sig")
