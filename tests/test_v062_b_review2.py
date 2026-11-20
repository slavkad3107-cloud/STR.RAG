# -*- coding: utf-8 -*-
"""v0.62, ветка v062-B — допроверка R_B (ДОПРОВЕРКА.md), п. 1: R-07 заново.

Обычная проверка ссылок и нормативов — без предела по числу и длине (как в main): перечень нормативов тома (25+ ссылок)
проверяется целиком, выдумка в его конце названа; «стало» длиннее 12 тыс. знаков с выдуманным письмом в конце — письмо
названо и по «Проверено — внести» в том не уходит. Ограничены только дорогие проверки (номера документов, записи
«№ … от …», названия, организации, даты и коды документов, токены): 300 разных на текст, в длинном (> 20 тыс. знаков) —
100; повтор — из памяти; сработавший предел — пометка отдельной строкой и запрет записи обоими путями.
Точные ускорения (слова большого пула, отказ записи буквенно-цифрового номера, места «№», вхождения цифровой части, один
обход вхождений номера) — результат тот же, что без них (сравнение с образцами и «ускорения выключены»).
Пометки B-09 и итоговая проверка (R-F-04, R-F-06) — tests/test_v062_b_marks.py."""
from __future__ import annotations

import time

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = ("Перечень нормативных документов, использованных при разработке раздела, приведён в подразделе 1.3 настоящего "
     "тома проектной документации.")
NORMS = [
    "Постановление Правительства Российской Федерации от 05.03.2007 № 145", "Федеральный закон от 10.01.2002 № 7-ФЗ",
    "Федеральный закон от 04.05.1999 № 96-ФЗ", "Федеральный закон от 24.06.1998 № 89-ФЗ", "ГОСТ 17.2.3.02-2014",
    "ГОСТ 17.4.3.04-85", "ГОСТ 17.5.3.04-83", "ГОСТ 17.5.3.06-85", "ГОСТ 17.4.1.02-83", "ГОСТ 33554-2015",
    "ГОСТ Р 59057-2020", "СП 51.13330.2011", "СП 131.13330.2020", "СП 47.13330.2016", "СНиП 23-03-2003",
    "СанПиН 2.1.3684-21", "СанПиН 1.2.3685-21", "СП 2.1.7.1386-03", "Приказ Минприроды России от 16.05.2000 № 372",
    "Приказ Минприроды России от 08.12.2020 № 1028", "Приказ Минприроды России от 27.11.2019 № 804",
    "Приказ Минприроды России от 19.11.2021 № 871", "Приказ Росприроднадзора от 22.05.2017 № 242",
    "Приказ Минсельхоза России от 13.12.2016 № 552", "Постановление Правительства РФ от 13.09.2016 № 913",
]
LIST = "\n".join(f"• {n};" for n in NORMS)
FAKE_N = "ГОСТ Р 99999-2099 «Охрана природы. Выдуманный стандарт»"
FAKE_L = "письмо Минприроды Псковской области от 01.02.2023 № 77-88/99999"
BIG = "Мероприятия по охране атмосферного воздуха выполняются в полном объёме. " * 200      # 14 тыс. знаков


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


def _doc():
    from docx import Document
    d = Document()
    for t in ("1. Общие сведения", LONG, "1.3. Нормативные документы", W, LONG):
        d.add_paragraph(t)
    return d


def _ans(shall, ents):
    return {"number": "53", "status": "accepted", "edit_was": W, "edit_shall": shall, "remark": "Актуализировать перечень "
            "нормативных документов.", "edit_location": "Том 6.3, п. 1.3", "target_volumes": ["6.3"], "sources": [],
            "attachments": [], "unsupported_entities_shall": ents, "unsupported_entities": ents, "was_verified": True,
            "answer": "Перечень актуализирован."}


# ───────────── 1. R-07: обычная проверка — без предела ─────────────
def test_r07b_volume_list_checked_whole(DW):
    """Перечень из 25 нормативов как «стало» (пробы проверяющего r30/r31): проверен целиком, без «не проверены»; выдумки в
    конце названы; ссылка из середины, которой нет в источниках (приказ № 372), — названа."""
    from pmoos.pipeline import volumes as V
    shall = LIST + "\n• " + FAKE_N + ";\n• " + FAKE_L + "."
    remark = "Актуализировать перечень нормативных документов."

    def guard(text, base):
        """Как у перепроверки: в замечании перечня нет (все 25 ссылок — «новые»), он есть в базе проекта (base)."""
        return DW._novel_entities(text, remark, extra_key=DW._alnum_key(base), extra_tokens=V.tok_norm(base), extra_text=base)
    t0 = time.time()
    ents = guard(shall, LIST)
    assert time.time() - t0 < 5
    assert DW.B_LONG_LABEL not in ents, ents
    assert any("99999-2099" in e for e in ents) and any("77-88/99999" in e for e in ents), ents
    assert not any("17.4.1.02" in e or "33554" in e or "372" in e for e in ents), ents
    # как у проверяющего: в базе нет приказа № 372 и ГОСТ 17.4.1.02-83 (19-я и 9-я ссылки перечня) — названы оба
    src = LIST.replace("• Приказ Минприроды России от 16.05.2000 № 372;\n", "").replace("• ГОСТ 17.4.1.02-83;\n", "")
    assert "372" not in src and "17.4.1.02" not in src
    ents2 = guard(shall, src)
    assert any("372" in e for e in ents2) and "ГОСТ 17.4.1.02-83" in ents2 and DW.B_LONG_LABEL not in ents2, ents2
    assert any("99999-2099" in e for e in ents2) and any("77-88/99999" in e for e in ents2), ents2
    # тот же перечень четыре раза подряд (16 тыс. знаков) — те же сущности, предела нет (повтор — из памяти)
    ents4 = guard((shall + "\n") * 4, src)
    assert set(ents4) == set(ents2), (ents4, ents2)
    # сдаточные: выдуманный норматив помечен у самого норматива
    from pmoos.output.answers_table import mark_text
    m = mark_text(shall, {"number": "53", "status": "accepted", "unsupported_entities": ents2})
    assert "99999-2099 [⚠ нет в источниках]" in m, m[-400:]


def test_r07b_long_shall_fake_letter_not_into_volume(DW):
    """«Стало» > 12 тыс. знаков с выдуманным письмом в конце: письмо названо, по «Проверено — внести» и обычным путём в
    том не уходит (заглушка «____ (уточнить)»)."""
    shall = W + " " + BIG + FAKE_L + "."
    ents = DW._novel_entities(shall, "Актуализировать перечень нормативных документов.")
    assert DW.B_LONG_LABEL not in ents and any("77-88/99999" in e for e in ents), ents
    p = DW.prepare_force_shall(shall, W, ents, [])
    assert "77-88/99999" not in p["shall"] and "____ (уточнить)" in p["real_placeholders"]
    for a in (_ans(shall, ents), dict(_ans(shall, ents), force_apply={"6.3": True})):
        plan, _ = DW.plan_corrections(_doc(), [a], "6.3")
        assert "77-88/99999" not in (plan[0].get("shall") or ""), plan[0]


def test_r07b_ordinary_refs_not_budgeted():
    """150 неподтверждённых нормативов — названы все, без пометки предела; 150 коротких номеров документов — предел
    дорогих проверок и пометка."""
    from pmoos.output import docx_writer as DW
    t = "Учтены: " + ", ".join(f"СП {100 + i}.13330.20{10 + i % 20}" for i in range(150)) + "."
    ents = DW._novel_entities(t, "замечание")
    assert DW.B_LONG_LABEL not in ents and len([e for e in ents if e.startswith("СП ")]) == 150
    t2 = "Учтены: " + "; ".join(f"справка № {1000 + i} от 0{1 + i % 9}.03.2021" for i in range(450)) + "."
    assert len(t2) < DW._B_LONG_CHARS and DW.B_LONG_LABEL in DW._novel_entities(t2, "замечание")
    # настоящий по размеру перечень из 40 писем (номер, дата, организация) — проверен целиком, без пометки предела
    t3 = "Учтены письма: " + "; ".join(f"письмо ФГБУ «Центр {i}» от 0{1 + i % 9}.0{1 + i % 9}.2021 № {10 + i}-{i}/исх"
                                       for i in range(40)) + "."
    ents3 = DW._novel_entities(t3, "замечание")
    assert DW.B_LONG_LABEL not in ents3 and len([e for e in ents3 if "/исх" in e]) == 40, ents3
    # повтор той же записи в счёт предела не идёт
    assert DW.B_LONG_LABEL not in DW._novel_entities("справка № 4521 от 01.02.2023; " * 2000, "замечание")


# ───────────── 1. R-07: предел сработал — только вручную ─────────────
GARB = "\n".join(f"Письмо № {i}-{i % 97}/р от {1 + i % 28}.0{1 + i % 9}.20{10 + i % 15} ООО «Фирма{i}»" for i in range(500))


def test_r07b_budget_hit_blocks_both_paths(DW):
    shall = W + "\n" + GARB
    ents = DW._novel_entities(shall, "Актуализировать перечень нормативных документов.")
    assert DW.B_LONG_LABEL in ents
    plan, _ = DW.plan_corrections(_doc(), [_ans(shall, ents)], "6.3")
    assert plan[0]["mode"] == "manual" and plan[0]["hint"] == DW.B_UNCHECKED_HINT, plan[0]
    plan2, _ = DW.plan_corrections(_doc(), [dict(_ans(shall, ents), force_apply={"6.3": True})], "6.3")
    assert plan2[0]["mode"] == "manual" and plan2[0].get("force_failed") and "проверены не полностью" in plan2[0]["hint"], \
        plan2[0]
    # ответ без списка перепроверки: план и «Проверено — внести» ищут сущности сами — тоже вручную
    a3 = _ans(shall, [])
    del a3["unsupported_entities_shall"], a3["unsupported_entities"]
    for a in (a3, dict(a3, force_apply={"6.3": True})):
        p3, _ = DW.plan_corrections(_doc(), [a], "6.3")
        assert p3[0]["mode"] == "manual" and "проверены не полностью" in p3[0]["hint"], p3[0]


def test_r07b_budget_hit_separate_line_and_reason():
    from pmoos.output import docx_writer as DW
    from pmoos.output.answers_table import unchecked_notes, mark_text
    from pmoos.pipeline.block1_answers import not_ready_reason
    a = _ans(W + "\n" + GARB, [DW.B_LONG_LABEL])
    assert unchecked_notes(a) and unchecked_notes(a)[0].startswith("⚠ РЕКВИЗИТЫ ПРОВЕРЕНЫ НЕ ПОЛНОСТЬЮ")
    assert unchecked_notes(_ans(W, [])) == []
    assert not_ready_reason(a).startswith("проверить реквизиты «стало» по источникам — программа сверила их не все")
    assert DW.B_LONG_LABEL not in mark_text(a["edit_shall"], a)
    # карточка: метка — не в списке «нет в источниках», а своим признаком (сервер) и своей строкой
    import importlib
    from pathlib import Path
    srv = importlib.import_module("app.gui.server")
    assert srv._wo_unchecked(["ООО «Х»", DW.B_LONG_LABEL]) == ["ООО «Х»"]
    assert srv._unchecked_reqs(a) and not srv._unchecked_reqs(_ans(W, []))
    html = (Path(srv.__file__).parent / "index.html").read_text(encoding="utf-8")
    assert "a.unchecked_reqs ?" in html and "a.unchecked_shall ?" in html


def test_r07b_garbage_still_seconds():
    """Сбойный ответ ИИ 50–80 тыс. знаков — по-прежнему секунды (перепроверка и сторож генерации)."""
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import section_gen as G
    big = "\n".join(f"Письмо № {i}-{i % 97}/р от {1 + i % 28}.0{1 + i % 9}.20{10 + i % 15} ООО «Фирма{i}»"
                    for i in range(1600))
    t0 = time.time()
    assert DW.B_LONG_LABEL in DW._novel_entities(big, "замечание")
    out = G.mark_unsupported_requisites(big, "контекст", pages={("f.pdf", 1): ["x"]})
    assert time.time() - t0 < 30 and out.endswith(G._B10_PARTIAL)


# ───────────── ускорения R-07 — результат тот же, что без них ─────────────
def _ref_tok_near(pool, tok, before=None, after=None, win_b=100, win_a=60, limit=20000):
    """Прежний _tok_near (main) — образец для сравнения."""
    if not pool or not tok:
        return False
    pat = " " + tok + " "
    i = pool.find(pat)
    n = 0
    while i >= 0 and n < limit:
        if (before is None or before.search(pool[max(0, i - win_b): i + 1])) and \
                (after is None or after.search(pool[i + len(pat) - 1: i + len(pat) + win_a])):
            return True
        i = pool.find(pat, i + 1)
        n += 1
    return False


def _ref_b_in_pools(tok, pools):
    """Прежний _b_in_pools (ea311a6) — образец для сравнения."""
    if not tok:
        return True
    for pl in pools:
        if not pl:
            continue
        if _ref_tok_near(pl, tok):
            return True
        i = pl.find(" " + tok)
        n = 0
        while i >= 0 and n < 200:
            j = i + 1 + len(tok)
            if pl[j:j + 2] == "г " or pl[j:j + 5] == "года ":
                return True
            i = pl.find(" " + tok, i + 1)
            n += 1
    return False


@pytest.fixture
def SMALLBIG(monkeypatch):
    """«Большой пул» — от 50 знаков: быстрые отказы по словам пула работают и на маленьких текстах теста."""
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_BIG_POOL", 50)
    for c in (DW._POOL_WORDS, DW._RAW_NO_POS, DW._RAW_PLAIN, DW._TOK_NORM_MEMO):
        c.clear()
    yield DW
    for c in (DW._POOL_WORDS, DW._RAW_NO_POS, DW._RAW_PLAIN, DW._TOK_NORM_MEMO):
        c.clear()


def test_fast_word_lookups_same_as_plain(SMALLBIG):
    import random
    import re
    DW = SMALLBIG
    rng = random.Random(7)
    words = ["1", "12", "5", "2020", "а", "от", "справка", "письмо", "6", "06", "2015г", "2015года", "р", "2015", "марта"]
    for _ in range(40):
        pool = " " + " ".join(rng.choice(words) for _ in range(rng.randint(30, 400))) + " "
        ctxs = [None, re.compile(" справк"), re.compile(" 2020 "), re.compile("(?:^| )письм")]
        for _ in range(120):
            tok = " ".join(rng.choice(words + ["фирма", "7794", "2015"]) for _ in range(rng.randint(1, 3)))
            b, a = rng.choice(ctxs), rng.choice(ctxs)
            wb, wa = rng.choice((10, 40, 150)), rng.choice((10, 40, 150))
            assert DW._tok_near(pool, tok, before=b, after=a, win_b=wb, win_a=wa) == \
                _ref_tok_near(pool, tok, before=b, after=a, win_b=wb, win_a=wa), (pool, tok)
            conds = [(rng.choice(ctxs), rng.choice(ctxs), rng.choice((10, 40, 150)), rng.choice((10, 40, 150)))
                     for _ in range(rng.randint(0, 4))]
            assert DW._tok_near_any(pool, tok, conds) == any(_ref_tok_near(pool, tok, bb, aa, x, y) for bb, aa, x, y in conds)
            assert DW._b_in_pools(tok, ("", pool)) == _ref_b_in_pools(tok, ("", pool)), (pool, tok)


def test_alnum_record_shortcuts_same_as_regex(SMALLBIG, monkeypatch):
    """_alnum_absent говорит «записи нет» только там, где её не находит и само выражение (небольшой текст и «база» из кэша);
    короткая запись по местам «№»/«N» — то же, что поиск выражением по всему тексту."""
    import random
    import re
    from pmoos.pipeline import volumes as V
    DW = SMALLBIG
    rng = random.Random(11)
    bits = ["№ ", "№", "N ", "n ", "5", "-", "/", "р", "Р", " ", "12", "М", "м", "а", ".", "\n", "П", "1", "A", "47",
            "9678", "‑", "–", ", ", "ё", "Ё", "123"]
    nums = ["5-5/р", "П-1", "М-123", "12-47/9678а", "1а", "а1", "5/р-12", "Ё-1", "12-А/47"]
    stat = {"absent": 0, "found": 0}
    for _ in range(400):
        raw = "".join(rng.choice(bits) for _ in range(rng.randint(20, 160)))
        for big in (False, True):
            if big:
                monkeypatch.setattr(DW, "_BIG_POOL", 10)
                monkeypatch.setattr(V, "_PROJECT_KEYS", {"T": (0.0, {"text": raw, "tokens": V.tok_norm(raw)})})
            else:
                monkeypatch.setattr(DW, "_BIG_POOL", 10 ** 9)
                monkeypatch.setattr(V, "_PROJECT_KEYS", {})
            for num in nums:
                rx = DW._alnum_record_rx(num)
                rxs = re.compile(r"(?:№|(?<![A-Za-zА-Яа-яЁё])N)\s*" + rx.pattern, re.I)
                hit, hits = bool(rx.search(raw)), bool(rxs.search(raw))
                stat["found"] += hit
                if DW._alnum_absent(num, raw):
                    stat["absent"] += 1
                    assert not hit and not hits, (num, raw)
                if big:
                    cand = DW._raw_no_pos(raw)
                    assert cand is not None and any(rxs.match(raw, q) for q in cand) == hits, (num, raw)
                anc = DW._alnum_anchor_hit(rx, num, raw)          # по вхождениям самой длинной цифровой части
                stat["anchor"] = stat.get("anchor", 0) + (anc is not None)
                assert anc is None or anc == hit, (num, raw, anc, hit)
    assert stat["absent"] > 500 and stat["found"] > 50 and stat["anchor"] > 1000, stat   # проверка не пустая
    # редкий знак, который re.I приравнивает к букве (ſ ~ s), — «не знаю», решает выражение
    assert DW._alnum_absent("s-1", "письмо № ſ-1 от") is False
    # запись через перенос строки, пробелы и другой регистр — найдена и по вхождениям цифровой части
    rx = DW._alnum_record_rx("12-47/9678а")
    assert DW._alnum_anchor_hit(rx, "12-47/9678а", "письмо № 12 - 47 /\n9678А от 05.03.2021") is True
    assert DW._alnum_anchor_hit(rx, "12-47/9678а", "письмо № 12-47/96780 и 112-47/9678а, 12-47-9678аб") is False
    assert DW._alnum_anchor_hit(DW._alnum_record_rx("5-5/рк"), "5-5/рк", "№ 5-5/рк") is None       # цифровая часть короткая


def test_guard_same_with_and_without_shortcuts(SMALLBIG, monkeypatch):
    """Сторож целиком: с ускорениями (слова пула, отказ записи, места «№», память нормализации) и без них — один ответ."""
    import random
    from pmoos.pipeline import volumes as V
    DW = SMALLBIG
    rng = random.Random(3)

    def piece():
        k = rng.randint(0, 9)
        d = f"{rng.randint(1, 28):02d}.{rng.randint(1, 12):02d}.20{rng.randint(15, 24)}"
        return [f"справка № {rng.randint(1, 9999)} от {d}", f"Письмо № {rng.randint(1, 30)}-{rng.randint(1, 9)}/р от {d}",
                f"ООО «Фирма{rng.randint(1, 6)}»", f"приказ Минприроды России от {d} № {rng.randint(1, 999)}",
                f"ТУ {rng.randint(1, 9)}-{rng.randint(10, 99)}-{rng.randint(100, 999)}",
                f"ГОСТ 17.{rng.randint(1, 5)}.3.0{rng.randint(1, 9)}-8{rng.randint(0, 9)}",
                f"письмо от {rng.randint(1, 28)} марта 20{rng.randint(15, 24)} г.", f"договор № П-{rng.randint(1, 9)}",
                f"протокол № {rng.randint(1, 30)}-{rng.randint(1, 9)}/А от {d}",
                f"ФГБУ «Центр{rng.randint(1, 4)}» № М-{rng.randint(100, 130)}"][k]

    for n in range(60):
        items = [piece() for _ in range(rng.randint(3, 25))]
        shall = "Учтены: " + "; ".join(items) + "."
        base = "; ".join(x for x in items if rng.random() < 0.4) + " " + " ".join(piece() for _ in range(30))
        basis = "Замечание. " + "; ".join(x for x in items if rng.random() < 0.2)
        toks = V.tok_norm(base)
        monkeypatch.setattr(V, "_PROJECT_KEYS", {"T": (0.0, {"text": base, "tokens": toks, "key": DW._alnum_key(base)})})
        args = dict(extra_key=DW._alnum_key(base), extra_tokens=toks)
        fast = DW._novel_entities(shall, basis, **args)
        with monkeypatch.context() as mp:
            mp.setattr(DW, "_pool_words", lambda p: None)
            mp.setattr(DW, "_alnum_absent", lambda num, raw: False)
            mp.setattr(DW, "_raw_no_pos", lambda raw: None)
            mp.setattr(DW, "_TOK_NORM_BIG", 10 ** 9)
            plain = DW._novel_entities(shall, basis, **args)
        assert fast == plain and DW.B_LONG_LABEL not in fast, (n, shall, fast, plain)


def test_new_refs_repeat_is_noop():
    """Та же ссылка с тем же окружением второй раз ничего не добавляет: текст, повторённый трижды, даёт те же ссылки."""
    from pmoos.output import docx_writer as DW
    pad = " " + "Мероприятия выполняются в полном объёме в соответствии с проектными решениями. " * 3 + "\n"
    for t in ("по ст. 87 ЗК РФ и СП 2.1.6.279-2015, согласовано" + pad,
              "справка № 4521 от 01.02.2023; приказ Минприроды России от 06.06.2017 № 273; ГОСТ Р 99999-2099;" + pad):
        assert DW._new_refs(t * 3, "замечание") == DW._new_refs(t, "замечание") != []
