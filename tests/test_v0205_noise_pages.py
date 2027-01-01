from pmoos.output import noise_request


def _outside(hints):
    data = {"pages": 25, "tables": [{"number": "2.7"}, {"number": "2.8"}]}
    return noise_request._outside_request({"2.7", "2.8", "2.9"}, data, {"tables": hints})


def test_show_remaining_table_with_verified_caption_only():
    hit = dict(number="2.9", page=22, title="Расчёт шума при совместной работе установок", repeated=False)
    assert _outside([hit]) == [dict(number="2.9", page=22)]
    for change in (
        dict(page=26),
        dict(page=True),
        dict(page=0),
        dict(repeated=True),
        dict(partial_title=True),
        dict(title="Выбросы при совместной работе"),
        dict(title="Оценка шума"),
    ):
        assert _outside([dict(hit, **change)]) == [dict(number="2.9")]
    assert _outside([hit, hit]) == _outside([]) == [dict(number="2.9")]


def test_covered_tables_are_not_shown_again():
    data = {"pages": 25, "tables": [{"number": "2.7"}, {"number": "2.8"}]}
    assert noise_request._outside_request({"2.7", "2.8"}, data, {}) == []
    assert noise_request._outside_request({"2.10", "2.7", "2.9"}, data, {}) == [
        dict(number="2.9"),
        dict(number="2.10"),
    ]
