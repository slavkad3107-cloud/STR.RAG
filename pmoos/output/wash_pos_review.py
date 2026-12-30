"""Чтение пары действующих оригиналов для проверки режима мойки. Без записи."""
from __future__ import annotations

import sys

from . import fee_review as fee, issue_sources, page_review, source_page
from . import staff_pos_review as staff, wash_pos_page, wash_review as wash
from ..pipeline.volnum import file_volume_token

_CHANGED = "Документы изменились. Заново откройте расчёт осадка в ООС и сверьте редакцию ПОС."
_LINK = "Не совпали титулы, шифр или пусковой комплекс. Сверьте обе книги с составом проекта."


def analyze(raw, page=1):
    return page_review.run(raw, page, "wash_pos", wash_pos_page._ERROR)


def _require(ok, msg=_CHANGED):
    if not ok:
        raise ValueError(msg)


def _pair(project, answer, original, token):
    root, index = source_page._index_state(project)
    try:
        name, entry = staff._source(project, answer, token, root)
    except ValueError as exc:
        raise ValueError(f"Проверьте редакцию ПОС. Нужен один действующий оригинал тома {token} "
                         "с тем же номером в имени PDF, в индексе и в ссылках карточки.") from exc
    pair = [original, (name, entry[2])]
    _require(name != original[0] and entry[2] != original[1] and entry[:2] == (root, index.get("index_generation")))
    _require(all(isinstance(info, dict) for info in index["files"].values()))
    paths = dict(pair)
    selected = {issue_sources._relative(k): v for k, v in index["files"].items()
                if k.replace("\\", "/") in paths}
    _require(len(selected) == 2)
    _require(selected[name].get("section") != "OOS" and selected[original[0]].get("section") != "POS", _LINK)
    disabled = issue_sources._editions(root, (), selected, exact=True, project=project)
    for path, digest in pair:
        _require(path.casefold() not in disabled and issue_sources._sha(selected[path].get("raw_sha")) == digest)
    for k, info in index["files"].items():
        key = k.replace("\\", "/")
        if key in selected or key.casefold() in disabled:
            continue
        _require(not (key.lower().endswith(".pdf") and file_volume_token(key.rsplit("/", 1)[-1]) == token)
                 and str(info.get("raw_sha") or "").lower() not in (entry[2], original[1]),
                 "В индексе есть второй экземпляр тома. Сверьте пути и выберите действующую редакцию.")
    return name, entry, pair


def _request(oos, pos, h):
    u = oos["inputs"]
    return (f"ООС, том {oos['volume']}, п. 5.1, лист {u['sheet']} (PDF {u['pdf']}). "
            f"В расчёте одна установка, {u['hours']} ч/сут, {u['days']} дн. "
            f"ПОС, том {pos['title']['token']}, п. {h['point']}, лист {h['sheet']} (PDF {h['page']}). "
            f"В графе «Количество» для «{h['lines'][0]}» ({h['model']}) указано {h['quantity']}. "
            "Уточните число установок, место, периоды и часы работы каждой, суммарный объём обработанной воды "
            "и основание расчёта на одну установку. Подтвердите фактическую модификацию и паспортный "
            f"расход {u['flow']} м³/ч, исходные концентрации, плотность и протокол по осадку "
            f"с влажностью {u['humidity']} % (проверьте приложение {u['appendix']}), порядок округления.")


def inspect(project, answer, shown_sha, *, pos_file=None, pos_sha=None):
    query = wash.requested(answer)
    source = issue_sources._relative(answer.get("oos_volume"))
    first = source_page._index_entry(project, source, registered=True)
    _require(first[2] and issue_sources._sha(shown_sha) == first[2])
    original = (source, first[2])
    start = staff._files(first[0], [original])
    oos = fee._inspect_volume(project, answer, query, shown_sha=shown_sha, wash_link=True)
    _require(oos["sha256"] == first[2] and first == source_page._index_entry(project, source, registered=True))
    mapped = oos["mapped"]
    name, entry, pair = _pair(project, answer, original, mapped["token"])
    _require(first[:2] == entry[:2])
    if pos_file is not None or pos_sha is not None:
        _require(pos_file == name and pos_sha == entry[2])
    before = staff._files(first[0], pair)
    _require(start == before[:len(start)])
    result = source_page.read_page(project, name, entry[2], 1, wash_pos=True)
    _require(not result.get("missing"), f"Загрузите оригинал ПОС, том {mapped['token']}, и повторите сверку.")
    t = result["title"]
    _require(t["token"] == mapped["token"] and t["code"] == mapped["code"]
             and t["pk"] == oos["title"]["pk"], _LINK)
    _require(result["sha256"] == entry[2] and first == source_page._index_entry(project, source, registered=True)
             and (name, entry, pair) == _pair(project, answer, original, mapped["token"]))
    _require(before == staff._files(first[0], pair, verify=True) == staff._files(first[0], pair))
    del result["page"]
    result.update(number=oos["number"], volume=oos["volume"], shown_sha=first[2], oos_file=source,
                  mapped=mapped, oos=oos["oos"], calculation=oos["inputs"])
    if fee._requested_volume(answer, wash._TASK):
        result["data_request"] = _request(oos, result, result["hits"][0])
    return result


if __name__ == "__main__":
    page_review.emit(wash_pos_page._review(sys.stdin.buffer.read()))
