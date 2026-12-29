"""TRACE Lite: единый источник истины для интерфейса, отчётов и results.csv.

Все признаки считаются только по transactions.csv (история, время, граф).
Оценка риска — подсказка аналитику, а не вывод о нарушении.
Это правила, а не обученная модель. Все веса и пороги — экспертные эвристики,
в том числе «Цепочка посредников» (+20) и «Двойной разрыв масштаба»: они
НЕ проверены на размеченных данных, точность и долю ложных тревог измерить нельзя.
Экспорт из командной строки: python scoring.py
"""
from __future__ import annotations

import io
from bisect import bisect_left, bisect_right
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "transactions.csv"
RESULTS_PATH = ROOT / "results.csv"

COLUMNS = ["transaction_id", "timestamp", "sender_account", "receiver_account",
           "amount", "channel", "city", "sender_account_age_days"]
REQUIRED = COLUMNS[:5]
RESULT_COLUMNS = ["TRANSACTION_ID", "RISK_SCORE"]
MAX_ROWS = 20_000

DEFAULT_THRESHOLD, MIN_THRESHOLD, MAX_THRESHOLD = 70, 50, 90
WATCH_FROM, HIGH_FROM = 40, 70

STATUS_NORMAL = "Норма"
STATUS_WATCH = "Наблюдение"
STATUS_REVIEW = "Отметить для проверки"

# Экспертные эвристики без валидации на разметке (см. описание модуля).
WEIGHTS = {"mismatch": 45, "mismatch_extreme": 70, "chain": 35, "relay": 20,
           "fan_out": 30, "spike": 25, "drain": 15, "loop": 15}
TITLES = {
    "mismatch": "Двойной разрыв масштаба", "chain": "Транзит", "relay": "Цепочка посредников",
    "fan_out": "Веер-рассылка", "spike": "Скачок суммы с серией", "drain": "Быстрое обнуление",
    "loop": "Закольцовка", "night": "Ночное время", "young": "Новый счёт", "city": "Смена города",
    "channel": "Непривычный канал", "group": "Понижение: групповой сбор",
    "cap": "Ограничение суммы контекста", "clip": "Ограничение шкалы 0–100",
}
# Почему сигнал может быть законным и что проверить.
INNOCENT = {
    "mismatch": ("разовая крупная покупка, возврат долга, продажа имущества", "подтверждающий документ и связь сторон"),
    "chain": ("перевод между своими счетами или расчёт за другого человека", "кому принадлежат счета по цепочке"),
    "relay": ("расчёты внутри группы компаний или семьи", "назначение каждого звена цепочки"),
    "fan_out": ("выплаты подрядчикам, возвраты клиентам", "есть ли договоры или реестр выплат"),
    "spike": ("сезонная закупка или разовое событие", "что изменилось у клиента в этот день"),
    "drain": ("деньги сразу ушли на заранее известный платёж", "был ли платёж запланирован"),
    "loop": ("ошибочный перевод и его возврат", "есть ли обращение о возврате"),
    "context": ("поездка, ночная смена, новое устройство", "обычное поведение клиента за более долгий срок"),
}
CONTEXT_POINTS = {"night": 4, "young": 4, "city": 3, "channel": 2}
CONTEXT_CAP = 10
GROUP_PENALTY = 20

PARAMS = {
    "window_min": 30,            # транзит, веер, обнуление, закольцовка
    "chain_ratio": (0.80, 1.05), # исходящая / входящая сумма
    "fan_min_receivers": 3,
    "spike_factor": 2.5,         # к медиане прошлых исходящих счёта
    "spike_min_history": 3,
    "series_window_min": 60,     # «пачка» для скачка суммы
    "series_min_ops": 3,
    "drain_ratio": (0.90, 1.10), # исходящие / входящие за окно
    "loop_max_hops": 4,
    "night_hours": (0, 6),       # [0, 6)
    "young_days": 30,
    "city_change_hours": 24,
    "channel_min_history": 3,
    "group_min_in": 8,
    "group_min_senders": 5,
    "group_max_median": 25_000,
    "group_max_out_share": 0.10,
    "group_amount_factor": 3,    # крупные входы сбора не понижаются
    "salary_min_age": 365,
    "salary_min_receivers": 8,
    "salary_hours": (8, 19),     # [8, 19)
    "salary_min_repeat_days": 20,
    "salary_repeat_share": 0.60,
    "mismatch_min_history": 3,   # прошлых операций у каждой стороны
    "mismatch_factor": 10,       # во сколько раз выше медианы обеих сторон
    "mismatch_extreme": 20,
    "relay_min_links": 3,        # переводов в цепочке
    "outlier_quantile": 0.99,    # крупнейшие суммы файла
    "outlier_dataset_factor": 10,  # и не меньше 10 медиан файла
    "outlier_sender_factor": 10,   # либо 10 медиан прошлых переводов отправителя
}


OUTLIER_FLAG = "large_single_outlier"
OUTLIER_NOTE = ("Крупный разовый перевод вне серии — требует ручной проверки, "
                "но не приравнивается автоматически к отмыванию")
SERIES_SIGNALS = {"chain", "relay", "fan_out", "spike", "loop"}


def level_for(score: int) -> str:
    if score >= HIGH_FROM:
        return "Высокий"
    return "Средний" if score >= WATCH_FROM else "Низкий"


def status_for(score: int, threshold: int = DEFAULT_THRESHOLD) -> str:
    if score >= threshold:
        return STATUS_REVIEW
    return STATUS_WATCH if score >= WATCH_FROM else STATUS_NORMAL


def load_data(source=DATA_PATH) -> tuple[pd.DataFrame, list[str]]:
    """Читает CSV. Нет обязательной колонки или строк — пустая таблица и понятная ошибка."""
    warnings: list[str] = []
    empty = pd.DataFrame(columns=COLUMNS)
    try:
        if hasattr(source, "getvalue"):
            data = source.getvalue()
            data = data.encode("utf-8") if isinstance(data, str) else data
        else:
            data = Path(source).read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1251")
            warnings.append("Файл не в UTF-8, прочитан как Windows-1251.")
        header = text.split("\n", 1)[0]
        sep = max(",;\t", key=header.count)
        raw = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False,
                          on_bad_lines="skip")
    except (OSError, ValueError) as exc:
        return empty, [f"Не удалось прочитать CSV: {exc}"]

    raw.columns = [str(c).strip().lower() for c in raw.columns]
    raw = raw.loc[:, ~raw.columns.duplicated()]
    missing = [c for c in REQUIRED if c not in raw.columns]
    if missing:
        return empty, [f"Нет обязательных колонок: {', '.join(missing)}. "
                       f"Ожидаются: {', '.join(COLUMNS)}."]
    if raw.empty:
        return empty, ["В файле есть заголовок, но нет ни одной операции."]
    if len(raw) > MAX_ROWS:
        return empty, [f"В файле {len(raw)} строк. Прототип принимает не больше {MAX_ROWS}."]
    for col in COLUMNS:
        if col not in raw.columns:
            raw[col] = ""
            warnings.append(f"Нет колонки {col}: связанные с ней признаки не считаются.")
    df = raw[COLUMNS].copy()
    for col in COLUMNS:
        df[col] = df[col].astype(str).str.strip()

    df["timestamp"] = pd.to_datetime(df["timestamp"], format="%Y-%m-%d %H:%M:%S",
                                     errors="coerce")
    for col in ("amount", "sender_account_age_days"):
        df[col] = pd.to_numeric(df[col], errors="coerce").replace(
            [float("inf"), float("-inf")], float("nan"))
    df.loc[df["amount"] <= 0, "amount"] = float("nan")
    df.loc[df["sender_account_age_days"] < 0, "sender_account_age_days"] = float("nan")

    checks = [
        (df["timestamp"].isna(), "невалидный или пустой timestamp"),
        (df["amount"].isna(), "пустая или невалидная сумма"),
        ((df["sender_account"] == "") | (df["receiver_account"] == ""), "нет отправителя или получателя"),
        (df["transaction_id"] == "", "пустой transaction_id"),
        (df["transaction_id"].duplicated(keep=False) & (df["transaction_id"] != ""), "повторяющийся transaction_id"),
    ]
    for mask, label in checks:
        if mask.any():
            warnings.append(f"Строк с проблемой «{label}»: {int(mask.sum())}.")
    return df, warnings


def _fmt(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def score(df: pd.DataFrame) -> pd.DataFrame:
    """Возвращает копию df с колонками risk_score, exception_flag, reasons и деталями."""
    p = PARAMS
    n = len(df)
    window = pd.Timedelta(minutes=p["window_min"])
    series_window = pd.Timedelta(minutes=p["series_window_min"])
    rows = df.reset_index(drop=True).to_dict("records")
    signals: list[dict[str, str]] = [{} for _ in range(n)]
    context: list[dict[str, str]] = [{} for _ in range(n)]
    flags: list[dict[str, str]] = [{} for _ in range(n)]

    # Полные копии строк не участвуют в графе, чтобы не создавать ложных серий.
    first_copy: dict[tuple, int] = {}
    copy_of: dict[int, int] = {}
    for i, r in enumerate(rows):
        key = tuple(str(r[c]) for c in COLUMNS)
        if r["transaction_id"] and key in first_copy:
            copy_of[i] = first_copy[key]
        else:
            first_copy[key] = i

    valid = [i for i, r in enumerate(rows)
             if i not in copy_of and pd.notna(r["timestamp"])
             and r["sender_account"] and r["receiver_account"]
             and r["sender_account"] != r["receiver_account"]]
    valid.sort(key=lambda i: (rows[i]["timestamp"], i))
    out: dict[str, list[int]] = {}
    inc: dict[str, list[int]] = {}
    for i in valid:
        out.setdefault(rows[i]["sender_account"], []).append(i)
        inc.setdefault(rows[i]["receiver_account"], []).append(i)

    def T(i):
        return rows[i]["timestamp"]

    def A(i):
        return rows[i]["amount"]

    links: list[tuple[int, int]] = []   # операции одного эпизода (для «дел»)
    hops: list[tuple[int, int]] = []    # пары «вход → пересылка»

    # 1. Транзитная цепочка: A→B, затем B→C (C≠A) с близкой суммой.
    low, high = p["chain_ratio"]
    for i in valid:
        a, b = rows[i]["sender_account"], rows[i]["receiver_account"]
        for j in out.get(b, []):
            if (T(i) < T(j) <= T(i) + window and rows[j]["receiver_account"] != a
                    and pd.notna(A(i)) and pd.notna(A(j)) and low <= A(j) / A(i) <= high):
                links.append((i, j))
                hops.append((i, j))
                mins = (T(j) - T(i)).total_seconds() / 60
                pct = A(j) / A(i) * 100
                signals[i]["chain"] = f"Транзит: получатель переслал {pct:.0f}% суммы дальше через {mins:.0f} мин ({rows[j]['transaction_id']})"
                signals[j]["chain"] = f"Транзит: пересылка {pct:.0f}% полученной суммы через {mins:.0f} мин после {rows[i]['transaction_id']}"

    # 1б. Цепочка посредников: длина самой длинной цепочки через операцию.
    before, after = {}, {}
    nxt, prv = {}, {}
    for i, j in hops:
        nxt.setdefault(i, []).append(j)
        prv.setdefault(j, []).append(i)
    for i in valid:  # valid отсортирован по времени, ссылки идут только вперёд
        before[i] = 1 + max((before[k] for k in prv.get(i, [])), default=0)
    for i in reversed(valid):
        after[i] = 1 + max((after[k] for k in nxt.get(i, [])), default=0)
    for i in valid:
        length = before[i] + after[i] - 1
        if length >= p["relay_min_links"]:
            signals[i]["relay"] = f"Цепочка посредников: {length} переводов подряд, этот — {before[i]}-й"

    # 1в. Свой признак — двойной разрыв масштаба: сумма несоразмерна и прошлым
    # переводам отправителя, и прошлым поступлениям получателя. Только прошлое.
    seen_out: dict[str, list[float]] = {}
    seen_in: dict[str, list[float]] = {}
    pending: list[int] = []
    for i in valid + [None]:
        if pending and (i is None or T(i) != T(pending[0])):
            for j in pending:
                if pd.notna(A(j)):
                    seen_out.setdefault(rows[j]["sender_account"], []).append(A(j))
                    seen_in.setdefault(rows[j]["receiver_account"], []).append(A(j))
            pending = []
        if i is None:
            break
        pending.append(i)
        a_hist = seen_out.get(rows[i]["sender_account"], [])
        b_hist = seen_in.get(rows[i]["receiver_account"], [])
        if pd.isna(A(i)) or min(len(a_hist), len(b_hist)) < p["mismatch_min_history"]:
            continue
        ka = A(i) / float(pd.Series(a_hist).median())
        kb = A(i) / float(pd.Series(b_hist).median())
        k = min(ka, kb)
        if k >= p["mismatch_factor"]:
            signals[i]["mismatch"] = (f"Двойной разрыв масштаба: в {ka:.0f}× больше обычного для отправителя "
                                      f"и в {kb:.0f}× — для получателя")
            signals[i]["mismatch_k"] = k

    # 2. Веер-рассылка: все операции внутри окна с >= N разными получателями.
    for sender, ids in out.items():
        for k, i in enumerate(ids):
            group = [j for j in ids[k:] if T(j) <= T(i) + window]
            receivers = {rows[j]["receiver_account"] for j in group}
            if len(receivers) >= p["fan_min_receivers"]:
                links.extend((i, j) for j in group)
                for j in group:
                    prev = signals[j].get("fan_count", 0)
                    if len(receivers) > prev:
                        signals[j]["fan_count"] = len(receivers)
                        signals[j]["fan_out"] = f"Веер: получателей за {p['window_min']} мин — {len(receivers)}"

    # 3. Скачок суммы + серия: только по прошлым операциям (до начала серии).
    times_of = {sender: [T(i) for i in ids] for sender, ids in out.items()}
    for sender, ids in out.items():
        for i in ids:
            if pd.isna(A(i)):
                continue
            # серия = максимум операций в любом окне series_window, содержащем i
            best, start = 0, T(i)
            times = times_of[sender]
            for k in range(bisect_left(times, T(i) - series_window), bisect_right(times, T(i))):
                size = bisect_right(times, times[k] + series_window) - k
                if size > best:
                    best, start = size, times[k]
            history = [A(j) for j in ids[:bisect_left(times, start)] if pd.notna(A(j))]
            if best >= p["series_min_ops"] and len(history) >= p["spike_min_history"]:
                usual = float(pd.Series(history).median())
                if usual > 0 and A(i) >= p["spike_factor"] * usual:
                    signals[i]["spike"] = f"Скачок: сумма в {A(i) / usual:.1f}× выше обычной ({_fmt(usual)}), серия из {best} операций"

    # 4. Быстрое обнуление: исходящие за окно ≈ входящим за то же окно.
    low, high = p["drain_ratio"]
    for account, ids in out.items():
        for i in ids:
            recent_in = [j for j in inc.get(account, [])
                         if T(i) - window <= T(j) < T(i) and pd.notna(A(j))]
            if not recent_in:
                continue
            first_in = min(T(j) for j in recent_in)
            sent = [j for j in ids if first_in < T(j) <= T(i) and pd.notna(A(j))]
            total_in = sum(A(j) for j in recent_in)
            ratio = sum(A(j) for j in sent) / total_in
            if low <= ratio <= high:
                text = f"Обнуление: за {p['window_min']} мин выведено {ratio * 100:.0f}% входящих"
                links.extend((i, j) for j in sent + recent_in)
                for j in sent + recent_in:
                    signals[j]["drain"] = text

    # 5. Возврат / закольцовка: путь по времени возвращается к отправителю.
    def find_loop(path):
        origin = rows[path[0]]["sender_account"]
        last = path[-1]
        for j in out.get(rows[last]["receiver_account"], []):
            if not (T(last) < T(j) <= T(path[0]) + window):
                continue
            if rows[j]["receiver_account"] == origin:
                return path + [j]
            if len(path) + 1 < p["loop_max_hops"]:
                found = find_loop(path + [j])
                if found:
                    return found
        return None

    for i in valid:
        cycle = find_loop([i])
        if cycle:
            text = f"Закольцовка: средства вернулись по цепочке из {len(cycle)} переводов за {p['window_min']} мин"
            links.extend((i, j) for j in cycle)
            for j in cycle:
                signals[j]["loop"] = text

    # Контекст (усилитель, не более CONTEXT_CAP).
    for i, r in enumerate(rows):
        t, age = r["timestamp"], r["sender_account_age_days"]
        if pd.notna(t) and p["night_hours"][0] <= t.hour < p["night_hours"][1]:
            context[i]["night"] = f"Контекст: ночное время ({t:%H:%M})"
        if pd.notna(age) and age < p["young_days"]:
            context[i]["young"] = f"Контекст: новый счёт ({int(age)} дн.)"
    for sender, ids in out.items():
        for k, i in enumerate(ids[1:], start=1):
            prev = ids[k - 1]
            city, prev_city = rows[i]["city"], rows[prev]["city"]
            if (city and prev_city and city != prev_city
                    and T(i) - T(prev) <= pd.Timedelta(hours=p["city_change_hours"])):
                context[i]["city"] = f"Контекст: смена города {prev_city} → {city}"
            used = [rows[j]["channel"] for j in ids[:k] if rows[j]["channel"]]
            if (len(used) >= p["channel_min_history"] and rows[i]["channel"]
                    and rows[i]["channel"] not in used):
                context[i]["channel"] = f"Контекст: непривычный канал ({rows[i]['channel']})"

    # Исключение: групповой сбор.
    for receiver, ids in inc.items():
        amounts = pd.Series([A(i) for i in ids], dtype=float).dropna()
        if amounts.empty:
            continue
        median = float(amounts.median())
        if (len(ids) >= p["group_min_in"]
                and len({rows[i]["sender_account"] for i in ids}) >= p["group_min_senders"]
                and median <= p["group_max_median"]
                and len(out.get(receiver, [])) <= p["group_max_out_share"] * len(ids)):
            for i in ids:
                if pd.notna(A(i)) and A(i) <= p["group_amount_factor"] * median:
                    flags[i]["group_collection_candidate"] = (
                        f"Понижение −{GROUP_PENALTY}: возможный групповой сбор "
                        f"({len(ids)} входов, {len(out.get(receiver, []))} выводов)")

    # Исключение: зарплата / регулярные выплаты.
    for sender, ids in out.items():
        day = [i for i in ids
               if p["salary_hours"][0] <= T(i).hour < p["salary_hours"][1]
               and pd.notna(rows[i]["sender_account_age_days"])
               and rows[i]["sender_account_age_days"] >= p["salary_min_age"]]
        batches: dict = {}
        for i in day:
            batches.setdefault(T(i).date(), []).append(i)
        batches = {d: b for d, b in batches.items()
                   if len({rows[i]["receiver_account"] for i in b}) >= p["salary_min_receivers"]}
        for date, batch in batches.items():
            # Перед выплатой не было крупного поступления (иначе это может быть транзит).
            start, total = min(T(i) for i in batch), sum(A(i) for i in batch if pd.notna(A(i)))
            funded = sum(A(j) for j in inc.get(sender, [])
                         if start - pd.Timedelta(hours=24) <= T(j) < start and pd.notna(A(j)))
            if funded >= 0.5 * total:
                continue
            receivers = {rows[i]["receiver_account"] for i in batch}
            repeated = any(
                abs((date - d).days) >= p["salary_min_repeat_days"]
                and len(receivers & {rows[i]["receiver_account"] for i in b}) / len(receivers) >= p["salary_repeat_share"]
                for d, b in batches.items())
            kind = ("повторяется тем же получателям" if repeated
                    else "повтор тем же получателям не проверить: в выгрузке один месяц")
            for i in batch:
                flags[i]["salary_candidate"] = f"Веерный сигнал исключён: массовая дневная выплата со старого счёта, {kind}"

    # «Дела»: операции, связанные сигналами, объединяются в один эпизод.
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, j in links:
        parent[find(j)] = find(i)

    # Крупные разовые суммы: отдельная очередь ручного контроля, баллы не меняет.
    all_amounts = df["amount"].dropna()
    median_all = float(all_amounts.median()) if len(all_amounts) else 0.0
    top_amount = float(all_amounts.quantile(p["outlier_quantile"])) if len(all_amounts) else 0.0
    big = p["outlier_dataset_factor"] * median_all
    outliers: set[int] = set()
    for sender, ids in out.items():
        for i in ids:
            if pd.isna(A(i)) or big <= 0 or A(i) < big:
                continue
            history = [A(j) for j in ids[:bisect_left(times_of[sender], T(i))] if pd.notna(A(j))]
            unusual = (len(history) >= p["spike_min_history"]
                       and A(i) >= p["outlier_sender_factor"] * float(pd.Series(history).median()))
            if A(i) >= top_amount or unusual:
                outliers.add(i)

    records = []
    for i, r in enumerate(rows):
        k = copy_of.get(i, i)
        sig = {name: text for name, text in signals[k].items() if name in WEIGHTS}
        ctx, fl = context[k], flags[k]
        removed = 0  # веерные баллы, снятые исключением «массовая выплата»
        if "salary_candidate" in fl and sig.pop("fan_out", None):
            removed = WEIGHTS["fan_out"]
        parts = []  # (код, баллы, текст); сумма баллов всегда равна risk_score
        for code, text in sig.items():
            points = WEIGHTS[code]
            if code == "mismatch" and signals[k]["mismatch_k"] >= p["mismatch_extreme"]:
                points = WEIGHTS["mismatch_extreme"]
            parts.append((code, points, text))
        parts.sort(key=lambda x: -x[1])
        base = sum(x[1] for x in parts)
        ctx_parts = [(c, CONTEXT_POINTS[c], t) for c, t in ctx.items()]
        raw_bonus = sum(x[1] for x in ctx_parts)
        bonus = min(raw_bonus, CONTEXT_CAP)
        parts += ctx_parts
        if raw_bonus > bonus:
            parts.append(("cap", bonus - raw_bonus, f"Контекст вместе даёт не больше {CONTEXT_CAP}"))
        penalty = 0
        if "group_collection_candidate" in fl:
            penalty = min(GROUP_PENALTY, base + bonus)
            parts.append(("group", -penalty, fl["group_collection_candidate"]))
        total = base + bonus - penalty
        # raw_score − discount, обрезанное до 0…100, всегда равно итогу.
        raw_score = base + bonus + removed
        discount = removed + (GROUP_PENALTY if "group_collection_candidate" in fl else 0)
        outlier = (k in outliers and not SERIES_SIGNALS & set(sig)
                   and "salary_candidate" not in fl)
        if total > 100:
            parts.append(("clip", 100 - total, "Оценка не превышает 100"))
            total = 100

        reasons = [f"{t} (+{v})" for c, v, t in parts if v > 0]
        notes = [OUTLIER_NOTE] if outlier else []
        if fl.get("salary_candidate"):
            notes.append(fl["salary_candidate"])
        if fl.get("group_collection_candidate"):
            notes.append(f"{fl['group_collection_candidate']}, учтено −{penalty}")
        if pd.isna(r["timestamp"]):
            notes.append("Нет корректного времени: временные и графовые признаки не считались")
        elif pd.isna(r["amount"]):
            notes.append("Нет корректной суммы: признаки по сумме не считались")
        elif not r["sender_account"] or not r["receiver_account"]:
            notes.append("Нет отправителя или получателя: связи не считались")
        notes = notes[:2]
        if not reasons:
            reasons = ["Поведенческих сигналов не найдено"]
        records.append({
            "risk_score": int(total),
            "raw_score": int(raw_score),
            "discount": int(discount),
            "final_score": int(total),
            "review_flag": OUTLIER_FLAG if outlier else "",
            "level": level_for(int(total)),
            "exception_flag": ";".join(sorted(fl)),
            "reasons": " | ".join(reasons[:3 - len(notes)] + notes),
            "signals": ",".join(c for c, _, _ in parts if c in WEIGHTS),
            "parts": parts,
            "group_id": find(k),
        })

    extra = pd.DataFrame(records, columns=["risk_score", "raw_score", "discount",
                                           "final_score", "review_flag", "level", "exception_flag", "reasons",
                                           "signals", "parts", "group_id"])
    out_df = pd.concat([df.reset_index(drop=True), extra], axis=1)
    # Номера дел: по убыванию максимальной оценки, только средний уровень и выше.
    out_df["case_id"] = ""
    hot = out_df.groupby("group_id")["risk_score"].max() if n else pd.Series(dtype=int)
    hot = hot[hot >= WATCH_FROM]
    if len(hot):
        totals = out_df.groupby("group_id")["amount"].max()
        order = sorted(hot.index, key=lambda g: (-hot[g], -(totals[g] if pd.notna(totals[g]) else 0), g))
        names = {g: f"D-{num:02d}" for num, g in enumerate(order, 1)}
        out_df["case_id"] = out_df["group_id"].map(names).fillna("")
    return out_df


def to_results(scored: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"TRANSACTION_ID": scored["transaction_id"],
                         "RISK_SCORE": scored["risk_score"].astype(int)}, columns=RESULT_COLUMNS)


def results_csv(scored: pd.DataFrame) -> str:
    return to_results(scored).to_csv(index=False, lineterminator="\n")


def detailed(scored: pd.DataFrame, threshold: int = DEFAULT_THRESHOLD) -> pd.DataFrame:
    """Подробная таблица для отчётов (не заменяет results.csv)."""
    res = scored[COLUMNS + ["raw_score", "discount", "final_score", "level", "case_id",
                            "exception_flag", "review_flag", "reasons"]].copy()
    res["status"] = [status_for(int(s), threshold) for s in res["final_score"]]
    return res


def cases(scored: pd.DataFrame) -> pd.DataFrame:
    """Одна строка на дело: эпизод из связанных операций."""
    records = []
    for case_id, g in scored[scored["case_id"] != ""].groupby("case_id"):
        g = g.sort_values("timestamp")
        top = g.loc[g["risk_score"].idxmax()]
        codes = [c for c in WEIGHTS if g["signals"].str.split(",").apply(lambda x: c in x).any()]
        records.append({
            "case_id": case_id,
            "score": int(top["risk_score"]),
            "level": level_for(int(top["risk_score"])),
            "operations": len(g),
            "accounts": len(set(g["sender_account"]) | set(g["receiver_account"])),
            "max_amount": g["amount"].max(),
            "start": g["timestamp"].min(),
            "title": " и ".join(TITLES[c].lower() for c in codes[:2]).capitalize(),
            "codes": codes,
            "lead": top["sender_account"],
        })
    cols = ["case_id", "score", "level", "operations", "accounts", "max_amount", "start",
            "title", "codes", "lead"]
    res = pd.DataFrame(records, columns=cols)
    return res.sort_values("case_id", key=lambda c: c.str[2:].astype(int)).reset_index(drop=True)


def account_profile(scored: pd.DataFrame, account: str) -> dict:
    sent = scored[scored["sender_account"] == account]
    got = scored[scored["receiver_account"] == account]
    both = pd.concat([sent, got])
    ages = sent["sender_account_age_days"].dropna()
    return {
        "account": account,
        "age_days": int(ages.max()) if len(ages) else None,
        "sent_n": len(sent), "sent_sum": float(sent["amount"].sum()),
        "got_n": len(got), "got_sum": float(got["amount"].sum()),
        "usual_out": float(sent["amount"].median()) if sent["amount"].notna().any() else None,
        "receivers": sent["receiver_account"].nunique(), "senders": got["sender_account"].nunique(),
        "channels": sorted(set(sent["channel"]) - {""}), "cities": sorted(set(sent["city"]) - {""}),
        "first": both["timestamp"].min(), "last": both["timestamp"].max(),
        "max_score": int(both["risk_score"].max()) if len(both) else 0,
        "cases": sorted(set(both["case_id"]) - {""}),
        "flags": sorted({f for v in both["exception_flag"] for f in v.split(";") if f}),
    }


def check_consistency(scored: pd.DataFrame, path=RESULTS_PATH) -> tuple[bool, str]:
    """Сверяет results.csv на диске с расчётом в памяти."""
    try:
        saved = pd.read_csv(path, dtype=str, keep_default_na=False)
    except (OSError, ValueError) as exc:
        return False, f"results.csv не прочитан: {exc}"
    expected = to_results(scored).astype(str)
    if list(saved.columns) != RESULT_COLUMNS:
        return False, f"Колонки отличаются: {list(saved.columns)}"
    if len(saved) != len(expected):
        return False, f"Строк в файле {len(saved)}, в расчёте {len(expected)}."
    diff = int((saved.values != expected.values).any(axis=1).sum())
    if diff:
        return False, f"Расхождений по строкам: {diff}. Выполните: python scoring.py"
    return True, f"results.csv совпадает с расчётом: {len(saved)} строк."


def main() -> None:
    df, warnings = load_data()
    for w in warnings:
        print("Предупреждение:", w)
    if df.empty:
        raise SystemExit("Нет данных: results.csv не изменён.")
    scored = score(df)
    RESULTS_PATH.write_text(results_csv(scored), encoding="utf-8")
    print(f"Записано {len(scored)} строк в {RESULTS_PATH.name}")
    print(f"Высокий уровень (от {HIGH_FROM}): {(scored['risk_score'] >= HIGH_FROM).sum()} операций")


if __name__ == "__main__":
    main()
