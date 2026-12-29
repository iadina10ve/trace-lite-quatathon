"""TRACE Lite: интерфейс аналитика. Запуск: streamlit run app.py"""
import hashlib
import io

import pandas as pd
import streamlit as st

import graph as tg
import scoring as s
import ui

st.set_page_config(page_title="TRACE Lite", layout="wide")

PAGES = ["Разбор дел", "Крупные суммы", "Операция", "Граф связей", "Счёт", "Пороги и исключения", "Экспорт"]
DECISIONS = ["Не рассмотрено", "Запросить пояснения", "Есть законное объяснение", "На углублённую проверку"]
SHOW = ["transaction_id", "raw_score", "discount", "final_score", "level", "case_id", "reasons",
        "exception_flag", "review_flag", "timestamp",
        "sender_account", "receiver_account", "amount", "channel", "city"]


@st.cache_data(show_spinner="Считаю признаки")
def analyse(data: bytes, code_version: str):
    df, warnings = s.load_data(io.BytesIO(data))
    return (s.score(df) if not df.empty else None), warnings


def go(page: str, **state) -> None:
    st.session_state.page = page
    st.session_state.update(state)


# ---------- источник данных и настройки ----------
with st.sidebar:
    st.markdown("### Данные")
    upload = st.file_uploader("Свой CSV", type=["csv"], help="Колонки: " + ", ".join(s.COLUMNS))
    st.markdown("### Настройки")
    threshold = st.slider("Порог очереди на проверку", s.MIN_THRESHOLD, s.MAX_THRESHOLD, s.DEFAULT_THRESHOLD)
    minutes = st.number_input("Минут на одно дело (допущение)", 1, 120, 15)
    contrast = st.toggle("Высокий контраст")

colors = ui.CONTRAST if contrast else ui.DARK
st.markdown(ui.css(colors), unsafe_allow_html=True)

is_demo = upload is None
if is_demo and not s.DATA_PATH.exists():
    st.error("Нет демо-файла transactions.csv рядом с app.py. Загрузите CSV в боковой панели.")
    st.stop()
raw = s.DATA_PATH.read_bytes() if is_demo else upload.getvalue()
digest = hashlib.sha256(raw).hexdigest()[:12]
scored, warnings = analyse(raw, str((s.ROOT / "scoring.py").stat().st_mtime))
if scored is None:
    st.error(" ".join(warnings))
    st.info("Исправьте файл и загрузите снова или уберите его, чтобы вернуться к демо-данным.")
    st.stop()

# Решения и выбор относятся только к текущему файлу.
if st.session_state.get("digest") != digest:
    for key in ("case", "op", "account", "center", "clicked"):
        st.session_state.pop(key, None)
    st.session_state.digest = digest
    st.session_state.decisions = {}
decisions = st.session_state.decisions

case_table = s.cases(scored)
queue = case_table[case_table["score"] >= threshold]
flagged = scored[scored["risk_score"] >= threshold]
large = scored[scored["review_flag"] == s.OUTLIER_FLAG].sort_values("amount", ascending=False)
accounts = sorted((set(scored["sender_account"]) | set(scored["receiver_account"])) - {""})

# ---------- первый экран ----------
st.title("TRACE Lite")
if len(queue):
    hours = len(queue) * minutes / 60
    headline = (f"К проверке {ui.plural(len(queue), 'дело', 'дела', 'дел')}: "
                f"{ui.plural(len(flagged), 'операция', 'операции', 'операций')}, около {hours:.1f} ч работы")
else:
    headline = f"При пороге {threshold} очередь пуста"
source = "демо-файл transactions.csv" if is_demo else upload.name
st.markdown(
    f'<div class="brief {"" if len(queue) else "calm"}"><h2>{headline}</h2>'
    f'<p>Крупных разовых сумм на ручной контроль: {len(large)}. '
    f'Система подсказывает, что посмотреть первым. Решение принимает аналитик. '
    f'Данные: {ui.escape(source)} — {ui.plural(len(scored), "операция", "операции", "операций")}, '
    f'{ui.plural(len(accounts), "счёт", "счёта", "счетов")}, общая сумма {ui.money(scored["amount"].sum())}.</p></div>',
    unsafe_allow_html=True)
for w in warnings:
    st.warning(w)

if st.session_state.get("page") not in PAGES:
    st.session_state.page = PAGES[0]
page = st.segmented_control("Раздел", PAGES, key="page", label_visibility="collapsed") or PAGES[0]


def remember(case_id: str) -> None:
    decisions[case_id] = [st.session_state[f"d_{digest}_{case_id}"],
                          st.session_state.get(f"n_{digest}_{case_id}", "")]


def open_account(account: str) -> None:
    go("Счёт", account=account)


def open_graph(account: str) -> None:
    go("Граф связей", center=account, graph_mode="Окрестность счёта")


def show_case(case_id: str) -> None:
    go("Граф связей", graph_mode="Вся сеть", graph_focus=case_id)


# ---------- разбор дел ----------
if page == "Разбор дел":
    if case_table.empty:
        st.info("Дел нет: ни одна операция не набрала 40 баллов.")
    else:
        left, right = st.columns([2, 3], gap="large")
        with left:
            scope = st.radio("Показывать", ["Очередь", "Все дела от 40 баллов"], horizontal=True)
            listed = queue if scope == "Очередь" else case_table
            if listed.empty:
                st.info("Выше порога дел нет. Переключитесь на все дела или снизьте порог.")
            ids = list(listed["case_id"])
            if st.session_state.get("case") not in set(case_table["case_id"]):
                st.session_state.case = case_table["case_id"].iloc[0]
            if ids and st.session_state.case not in ids:
                st.session_state.case = ids[0]
            with st.container(height=620, border=False):
                for c in listed.itertuples():
                    mark = {"Высокий": "🔴", "Средний": "🟡"}[c.level]
                    done = " ✓" if decisions.get(c.case_id, [DECISIONS[0]])[0] != DECISIONS[0] else ""
                    st.button(f"{mark} {c.score} · {c.case_id} · {c.title}{done}", key=f"b_{c.case_id}",
                              width="stretch", type="primary" if c.case_id == st.session_state.case else "secondary",
                              on_click=go, args=("Разбор дел",), kwargs={"case": c.case_id})
        with right:
            case = case_table.set_index("case_id").loc[st.session_state.case]
            cid = st.session_state.case
            rows = scored[scored["case_id"] == cid]
            st.markdown(ui.head(case["score"], f"{cid}: {case['title']}",
                                f"{ui.plural(int(case['operations']), 'операция', 'операции', 'операций')}, "
                                f"{ui.plural(int(case['accounts']), 'счёт', 'счёта', 'счетов')}, "
                                f"крупнейший перевод {ui.money(case['max_amount'])}"), unsafe_allow_html=True)
            checks = [ui.INNOCENT[c][1] for c in case["codes"] if c in ui.INNOCENT][:2]
            st.markdown(f"**Следующий шаг:** проверить {'; '.join(checks) or 'назначение операции'}. "
                        "Система ничего не блокирует.")
            saved = decisions.get(cid, [DECISIONS[0], ""])
            choice = st.radio("Ваше решение", DECISIONS, index=DECISIONS.index(saved[0]),
                              horizontal=True, key=f"d_{digest}_{cid}",
                              on_change=remember, args=(cid,))
            note = st.text_input("Комментарий (без персональных данных)", saved[1], key=f"n_{digest}_{cid}")
            decisions[cid] = [choice, note]
            st.markdown(ui.trail(rows.head(25)), unsafe_allow_html=True)
            if len(rows) > 25:
                st.caption(f"Показано 25 из {len(rows)} операций. Все есть в отчёте по счёту.")
            top = rows.loc[rows["risk_score"].idxmax()]
            st.markdown(f"**Из чего складывается {top['risk_score']}** (операция {top['transaction_id']})")
            st.markdown(ui.factors(top["parts"]), unsafe_allow_html=True)
            st.markdown(ui.not_a_verdict({c for p in rows["parts"] for c, _, _ in p}), unsafe_allow_html=True)

            st.caption("Решения живут до закрытия вкладки. Чтобы сохранить их, скачайте на странице «Экспорт».")
            a, b = st.columns(2)
            a.button("Показать дело на графе", on_click=show_case, args=(cid,), width="stretch")
            b.button(f"Справка по счёту {case['lead']}", on_click=open_account, args=(case["lead"],), width="stretch")

# ---------- крупные суммы ----------
elif page == "Крупные суммы":
    st.subheader("Крупные суммы — ручной контроль")
    st.markdown(f"{s.OUTLIER_NOTE}. Очередь отдельная: **баллы она не меняет**. "
                "Сюда попадает перевод вне цепочек, веера и серий, не меньше "
                f"{s.PARAMS['outlier_dataset_factor']} медиан файла, если он входит в 1% крупнейших "
                f"или в {s.PARAMS['outlier_sender_factor']}+ раз выше прошлой медианы отправителя.")
    if large.empty:
        st.info("В этих данных таких переводов нет.")
    else:
        st.dataframe(large[["transaction_id", "amount", "final_score", "level", "sender_account",
                            "receiver_account", "timestamp", "reasons"]], hide_index=True, width="stretch")
        st.download_button("Скачать очередь (CSV)", ui.safe_csv(large[SHOW]), "large_single_outliers.csv", "text/csv")

# ---------- операция ----------
elif page == "Операция":
    query = st.text_input("Поиск по transaction_id или счёту").strip().upper()
    ordered = scored.sort_values(["risk_score", "amount"], ascending=False, kind="stable")
    if query:
        hit = ordered[["transaction_id", "sender_account", "receiver_account"]].apply(
            lambda col: col.str.upper().str.contains(query, regex=False)).any(axis=1)
        ordered = ordered[hit]
    if ordered.empty:
        st.info("Ничего не найдено. Проверьте номер операции или счёта.")
    else:
        labels = {i: f"{r.transaction_id or '(без id)'} · {r.risk_score} · {r.sender_account} → {r.receiver_account}"
                  for i, r in zip(ordered.index, ordered.itertuples())}
        if st.session_state.get("op") not in labels:
            st.session_state.op = ordered.index[0]
        idx = st.selectbox("Операция", list(labels), format_func=labels.get, key="op")
        row = scored.loc[idx]
        a, b = st.columns([3, 2], gap="large")
        with a:
            st.markdown(ui.head(row["risk_score"], f"{row['level']} уровень риска",
                                s.status_for(int(row["risk_score"]), threshold)), unsafe_allow_html=True)
            st.markdown(f"**Причины:** {row['reasons']}".replace(" | ", "; "))
            st.markdown(ui.factors(row["parts"]), unsafe_allow_html=True)
            st.caption(ui.arithmetic(row))
            if row["review_flag"]:
                st.markdown(ui.outlier_note(), unsafe_allow_html=True)
            st.markdown(ui.not_a_verdict({c for c, _, _ in row["parts"]}), unsafe_allow_html=True)
        with b:
            st.markdown(ui.facts([
                ("Сумма", ui.money(row["amount"])),
                ("Время", "нет данных" if pd.isna(row["timestamp"]) else f"{row['timestamp']:%d.%m.%Y %H:%M}"),
                ("Канал", row["channel"] or "нет данных"), ("Город", row["city"] or "нет данных"),
                ("Дело", row["case_id"] or "не входит")]), unsafe_allow_html=True)
            for label, account in (("Отправитель", row["sender_account"]), ("Получатель", row["receiver_account"])):
                if account:
                    p = s.account_profile(scored, account)
                    st.markdown(f"**{label} {account}**")
                    st.markdown(ui.facts(ui.profile_facts(p)[:6]), unsafe_allow_html=True)
                    st.button(f"Полная справка: {account}", key=f"op_{label}", on_click=open_account, args=(account,))

# ---------- граф ----------
elif page == "Граф связей":
    g = tg.build(scored)
    modes = ["Вся сеть", "Окрестность счёта", "Цепочки посредников", "Компоненты и сообщества"]
    if st.session_state.get("graph_mode") not in modes:
        st.session_state.graph_mode = modes[0]
    mode = st.radio("Что показать", modes, horizontal=True, key="graph_mode")
    view, center, group = g, None, None
    if mode == "Окрестность счёта" and accounts:
        c1, c2 = st.columns([3, 1])
        if st.session_state.get("center") not in accounts:
            st.session_state.center = queue["lead"].iloc[0] if len(queue) else accounts[0]
        center = c1.selectbox("Счёт в центре", accounts, key="center")
        hops = c2.radio("Шагов от счёта", [1, 2], horizontal=True)
        view, hidden = tg.neighborhood(g, center, hops)
        if hidden:
            st.caption(f"Скрыто {hidden} дальних узлов: показаны {tg.MAX_NODES} самых близких и рискованных.")
    elif mode == "Цепочки посредников":
        chain_ids = case_table[case_table["codes"].apply(lambda c: "chain" in c)]["case_id"]
        view = tg.build(scored[scored["case_id"].isin(chain_ids)])
    elif mode == "Компоненты и сообщества":
        floor = st.select_slider("Учитывать операции с оценкой от", [0, 40, 70], value=40)
        view = tg.build(scored[scored["risk_score"] >= floor])
        parts = sorted(tg.nx.weakly_connected_components(view), key=len, reverse=True)
        group = tg.communities(view)
        st.caption(f"Компонент связности: {len(parts)}. Сообществ (метод Лувена): {len(set(group.values()))}. "
                   "Заливка узла — сообщество, обводка и свечение — риск. "
                   "Сообщество показывает плотные связи, а не сговор.")

    data = tg.payload(view, scored, case_table, group)
    data["status"] = {"source": source, "threshold": threshold}
    try:
        st.iframe(tg.html(data, colors, center, st.session_state.pop("graph_focus", None)), height=700)
    except RuntimeError as exc:
        st.error(str(exc))
    st.caption("Цвета узлов фиксированы по уровням 40 и 70; ползунок порога меняет очередь, а не цвета. "
               "Тяните узлы или фон, колесо мыши меняет масштаб. Нажмите на узел, чтобы подсветить его связи. "
               "Стрелки ← → листают дела, когда граф в фокусе.")

    shown = [n["id"] for n in sorted(data["nodes"], key=lambda n: -n["score"])]
    if shown:
        a, b = st.columns([3, 1], vertical_alignment="bottom")
        chosen = a.selectbox("Открыть справку по счёту с этого графа", shown)
        b.button("Открыть справку", on_click=open_account, args=(chosen,), width="stretch")
    if mode == "Компоненты и сообщества" and data["nodes"]:
        table = []
        for n, nodes in enumerate(parts[:20], 1):
            e = view.subgraph(nodes)
            table.append({"компонента": n, "счетов": len(nodes), "связей": e.number_of_edges(),
                          "макс. оценка": max(e.nodes[x]["score"] for x in e),
                          "счета": ", ".join(sorted(nodes)[:8]) + (" …" if len(nodes) > 8 else "")})
        st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")

# ---------- счёт ----------
elif page == "Счёт":
    if not accounts:
        st.info("В данных нет счетов.")
    else:
        if st.session_state.get("account") not in accounts:
            st.session_state.account = queue["lead"].iloc[0] if len(queue) else accounts[0]
        account = st.selectbox("Счёт", accounts, key="account")
        profile = s.account_profile(scored, account)
        rows = scored[(scored["sender_account"] == account) | (scored["receiver_account"] == account)]
        st.markdown(ui.head(profile["max_score"], account, "максимальная оценка среди операций счёта"),
                    unsafe_allow_html=True)
        st.markdown(ui.facts(ui.profile_facts(profile)), unsafe_allow_html=True)
        a, b, c = st.columns(3)
        a.download_button("Скачать отчёт (HTML)", ui.account_report(profile, rows, decisions, threshold),
                          f"report_{digest}.html", "text/html", width="stretch")
        b.download_button("Скачать операции (CSV)", ui.safe_csv(rows[SHOW]), f"account_{digest}.csv",
                          "text/csv", width="stretch")
        c.button("Показать связи", on_click=open_graph, args=(account,), width="stretch")
        st.dataframe(rows.sort_values("timestamp")[SHOW], hide_index=True, width="stretch")

# ---------- пороги и исключения ----------
elif page == "Пороги и исключения":
    st.subheader("Что меняет порог")
    compare = []
    for t in sorted({50, 70, 90, threshold}):
        part = scored[scored["risk_score"] >= t]
        n_cases = int((case_table["score"] >= t).sum())
        weak = part[(part["exception_flag"] != "") | (part["signals"].str.split(",").str.len() == 1)]
        compare.append({"порог": t, "операций": len(part), "дел": n_cases,
                        "доля потока": f"{len(part) / len(scored):.1%}",
                        "часов": round(n_cases * minutes / 60, 1),
                        "на одном признаке или с исключением": f"{len(weak)} из {len(part)}"})
    st.dataframe(pd.DataFrame(compare), hide_index=True, width="stretch")
    st.warning("Скрытой разметки нет: точность и долю ложных тревог измерить нельзя. Последняя колонка — "
               "прокси, а не измерение: отметки на одном признаке или с исключением могут оказаться и "
               "верными, и ложными, а отметки с несколькими признаками тоже могут быть ложными. "
               "Веса, «Цепочка посредников» и «Двойной разрыв масштаба» — экспертные эвристики без валидации.")
    st.subheader("Исключения")
    st.markdown(f"""
**Групповой сбор** — у получателя не меньше {s.PARAMS['group_min_in']} небольших входов от
{s.PARAMS['group_min_senders']}+ отправителей и почти нет выводов. Оценка снижается на {s.GROUP_PENALTY}.
Крупный для этого получателя перевод не снижается.

**Массовая выплата (зарплатный тип, `salary_candidate`)** — старый счёт днём платит {s.PARAMS['salary_min_receivers']}+ получателям
без крупного поступления перед этим. Веерный сигнал не учитывается.
**Ограничение выборки:** в данных один месяц, повторных выплат тем же получателям в нём нет. Поэтому это
только кандидат по форме операции, регулярность не подтверждена.

**Транзит** — не исключение, а сигнал. Законные причины возможны, поэтому это повод проверить.
""")
    flag = st.radio("Операции с меткой", ["group_collection_candidate", "salary_candidate"], horizontal=True)
    subset = scored[scored["exception_flag"].str.contains(flag)]
    zeros = int(((subset["final_score"] == 0) & (subset["discount"] > 0)).sum())
    st.info(f"Это отфильтрованный список кандидатов на исключение, а не ошибки расчёта. "
            f"Операций: {len(subset)}, из них с итогом 0 после понижения: {zeros}. "
            "Итог = raw_score − discount, но не ниже 0 и не выше 100.")
    st.dataframe(subset[["transaction_id", "raw_score", "discount", "final_score", "amount",
                         "sender_account", "receiver_account", "reasons"]], hide_index=True, width="stretch")

# ---------- экспорт ----------
else:
    st.subheader("results.csv")
    st.markdown(f"Две колонки, `TRANSACTION_ID,RISK_SCORE`, по строке на операцию в исходном порядке. "
                f"Высокая подозрительность — от {s.HIGH_FROM}. Ползунок порога на этот файл не влияет.")
    csv_text = s.results_csv(scored)
    st.download_button("Скачать results.csv", csv_text.encode("utf-8"), "results.csv", "text/csv")
    if is_demo:
        if st.button("Записать results.csv в корень репозитория"):
            try:
                s.RESULTS_PATH.write_text(csv_text, encoding="utf-8")
                st.success("results.csv записан.")
            except OSError as exc:
                st.error(f"Не удалось записать файл: {exc}. Скачайте его кнопкой выше.")
        ok, message = s.check_consistency(scored)
        (st.success if ok else st.error)(message)
    else:
        st.info("Открыт ваш файл, поэтому results.csv в репозитории не перезаписывается.")
    st.dataframe(s.to_results(scored), hide_index=True, width="stretch", height=260)

    st.subheader("Отчёты")
    a, b, c = st.columns(3)
    a.download_button("Подробная таблица", ui.safe_csv(s.detailed(scored, threshold)),
                      "detailed_report.csv", "text/csv", width="stretch")
    b.download_button("Дела", ui.safe_csv(case_table.drop(columns="codes")), "cases.csv", "text/csv",
                      width="stretch")
    log = pd.DataFrame([{"case_id": k, "decision": v[0], "comment": v[1]} for k, v in sorted(decisions.items())
                        if v[0] != DECISIONS[0] or v[1]], columns=["case_id", "decision", "comment"])
    c.download_button("Решения аналитика", ui.safe_csv(log), "decisions.csv", "text/csv",
                      width="stretch", disabled=log.empty)
