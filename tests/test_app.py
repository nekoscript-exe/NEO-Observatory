from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
import requests
from streamlit.testing.v1 import AppTest

import app


APP_PATH = Path(app.__file__).resolve()
DAY = date(2026, 9, 1)
NEXT_DAY = DAY + timedelta(days=1)
TEST_KEY = "llave-exclusiva-de-prueba"


def asteroid(identifier="1", day=DAY, diameter=25, speed=20000, distance=50000, hazardous=True):
    return {
        "id": identifier,
        "name": f"Objeto {identifier}",
        "absolute_magnitude_h": "23.1",
        "estimated_diameter": {
            "meters": {"estimated_diameter_min": diameter, "estimated_diameter_max": diameter}
        },
        "is_potentially_hazardous_asteroid": hazardous,
        "close_approach_data": [{
            "close_approach_date": day.isoformat(),
            "orbiting_body": "Earth",
            "relative_velocity": {"kilometers_per_hour": str(speed)},
            "miss_distance": {"kilometers": str(distance)},
        }],
    }


@pytest.fixture
def dataset():
    return app.normalize({
        DAY.isoformat(): [
            asteroid(),
            asteroid("2", diameter=100, speed=30000, distance=25000, hazardous=False),
        ],
        NEXT_DAY.isoformat(): [
            asteroid(day=NEXT_DAY, speed=10000),
            asteroid("3", day=NEXT_DAY, diameter=300, speed=40000),
        ],
    }, DAY, NEXT_DAY)


def test_date_blocks_cover_all_days_once():
    blocks = list(app.date_blocks(app.START, app.END))
    covered = [first + timedelta(days=index) for first, last in blocks
               for index in range((last - first).days + 1)]
    assert len(blocks) == 13
    assert all(0 <= (last - first).days <= 6 for first, last in blocks)
    assert covered == [app.START + timedelta(days=i) for i in range(91)]
    assert list(app.date_blocks(DAY, DAY)) == [(DAY, DAY)]
    with pytest.raises(ValueError):
        list(app.date_blocks(NEXT_DAY, DAY))


def test_normalization_deduplicates_using_day_and_time():
    record = asteroid()
    record["close_approach_data"][0]["close_approach_date_full"] = "2026-Sep-01 12:30"
    duplicate = deepcopy(record)
    duplicate["name"] = None
    duplicate["absolute_magnitude_h"] = None
    later = deepcopy(record["close_approach_data"][0])
    later["close_approach_date_full"] = "2026-Sep-01 12:31"
    record["close_approach_data"].append(later)
    result = app.normalize({DAY.isoformat(): [duplicate, record]}, DAY, DAY)
    assert (result.original, result.discarded, result.duplicates) == (3, 1, 1)
    assert list(result.rows["instante"].dt.minute) == [30, 31]
    assert list(result.rows["nombre"]) == ["Objeto 1", "Objeto 1"]
    assert list(result.rows["magnitud"]) == [23.1, 23.1]
    assert result.rows.iloc[0]["distancia"] == 50000.0


def test_epoch_is_normalized_to_utc():
    record = asteroid()
    record["close_approach_data"][0]["epoch_date_close_approach"] = 1788220800000
    data = app.normalize({DAY.isoformat(): [record]}, DAY, DAY)
    assert len(data.rows) == 1
    assert data.rows.iloc[0]["instante"].isoformat() == "2026-09-01T00:00:00+00:00"


@pytest.mark.parametrize("field,value", [
    ("orbiting_body", "Mars"), ("close_approach_date", "2026-02-30"),
    ("close_approach_date", NEXT_DAY.isoformat()),
    ("relative_velocity", {"kilometers_per_hour": "-1"}),
    ("miss_distance", {"kilometers": "Infinity"}),
    ("relative_velocity", {"kilometers_per_hour": True}),
    ("close_approach_date_full", "2026-Sep-02 12:00"),
    ("epoch_date_close_approach", "inválida"),
])
def test_invalid_approaches_are_counted(field, value):
    record = asteroid()
    record["close_approach_data"][0][field] = value
    result = app.normalize({DAY.isoformat(): [record]}, DAY, DAY)
    assert result.rows.empty
    assert (result.original, result.discarded) == (1, 1)


def test_optional_fields_and_invalid_diameter():
    record = asteroid()
    record.pop("absolute_magnitude_h")
    record.pop("name")
    invalid = asteroid(diameter=-1)
    data = app.normalize({DAY.isoformat(): [record, invalid, {}]}, DAY, DAY)
    assert (data.original, data.discarded) == (3, 2)
    assert data.rows.iloc[0]["nombre"] == "Sin nombre"
    assert pd.isna(data.rows.iloc[0]["magnitud"])


def test_size_boundaries():
    diameters = (24.99, 25, 99.99, 100, 249.99, 250, 999.99, 1000)
    expected = [app.SIZES[index] for index in (0, 1, 1, 2, 2, 3, 3, 4)]
    items = [asteroid(str(i), diameter=d) for i, d in enumerate(diameters)]
    result = app.normalize({DAY.isoformat(): items}, DAY, DAY)
    assert result.rows["tamaño"].tolist() == expected


def test_filters_and_metrics(dataset):
    args = (DAY, NEXT_DAY, app.SIZES, None, (0, 500))
    assert app.metrics(app.filter_rows(dataset.rows, *args)) == {
        "approaches": 4, "objects": 3, "mean_speed": 25000.0, "min_distance": 25000.0,
        "hazardous": 2,
    }
    filtered = app.filter_rows(dataset.rows, DAY, DAY, ["Mediano"], False, (100, 100))
    assert app.metrics(filtered) == {
        "approaches": 1, "objects": 1, "mean_speed": 30000.0, "min_distance": 25000.0,
        "hazardous": 0,
    }


def test_empty_and_correlation(dataset):
    empty = app.normalize({}, DAY, DAY)
    assert app.metrics(empty.rows) == {
        "approaches": 0, "objects": 0, "mean_speed": None, "min_distance": None,
        "hazardous": 0,
    }
    assert app.pearson(empty.rows) is None
    assert app.pearson(dataset.rows.iloc[:2]) is None
    assert -1 <= app.pearson(dataset.rows) <= 1


@pytest.mark.parametrize("status,retries", [(400, 1), (401, 1), (403, 1), (429, 3), (503, 3), (302, 1)])
def test_http_errors_are_safe(monkeypatch, status, retries):
    monkeypatch.setattr(app, "sleep", Mock())
    session = Mock()
    session.get.return_value = Mock(status_code=status, headers={}, text=TEST_KEY)
    with pytest.raises(app.FeedError, match=str(status)) as captured:
        app.request_feed(session, DAY, DAY, TEST_KEY)
    assert session.get.call_count == retries
    assert TEST_KEY not in str(captured.value)
    assert session.get.call_args.kwargs["allow_redirects"] is False


def test_rate_limit_respects_retry_after(monkeypatch):
    wait = Mock()
    monkeypatch.setattr(app, "sleep", wait)
    session = Mock()
    session.get.return_value = Mock(status_code=429, headers={"Retry-After": "60"})
    with pytest.raises(app.FeedError, match="429"):
        app.request_feed(session, DAY, DAY, TEST_KEY)
    assert session.get.call_count == 1
    wait.assert_not_called()


@pytest.mark.parametrize("error", [requests.Timeout, requests.ConnectionError, requests.RequestException])
def test_transport_errors_never_render_request_details(monkeypatch, error, caplog):
    monkeypatch.setattr(app, "sleep", Mock())
    session = Mock()
    session.get.side_effect = error(f"{app.API_URL}?api_key={TEST_KEY}")
    with pytest.raises(app.FeedError) as captured:
        app.request_feed(session, DAY, DAY, TEST_KEY)
    assert TEST_KEY not in str(captured.value)
    assert TEST_KEY not in caplog.text


@pytest.mark.parametrize("payload", [[], {"near_earth_objects": []}, {"near_earth_objects": {"x": []}}])
def test_unexpected_json(payload):
    response = Mock(status_code=200)
    response.json.return_value = payload
    session = Mock()
    session.get.return_value = response
    with pytest.raises(app.FeedError, match="estructura|grupos"):
        app.request_feed(session, DAY, DAY, TEST_KEY)


def test_invalid_json_is_sanitized():
    session = Mock()
    session.get.return_value.status_code = 200
    session.get.return_value.json.side_effect = ValueError(TEST_KEY)
    with pytest.raises(app.FeedError, match="JSON inválido") as captured:
        app.request_feed(session, DAY, DAY, TEST_KEY)
    assert TEST_KEY not in str(captured.value)


def test_load_expands_only_when_needed_and_caches(monkeypatch):
    prior = DAY - timedelta(days=7)
    fetch = Mock(side_effect=[
        {DAY.isoformat(): [asteroid()]},
        {prior.isoformat(): [asteroid(day=prior)]},
    ])
    monkeypatch.setattr(app, "request_feed", fetch)
    monkeypatch.setattr(app, "MIN_RECORDS", 2)
    app.load_dataset.clear()
    try:
        for _ in range(2):
            data = app.load_dataset(DAY, DAY, "fingerprint", TEST_KEY)
            assert (data.start, data.end, len(data.rows)) == (prior, DAY, 2)
        assert [call.args[1:3] for call in fetch.call_args_list] == [
            (DAY, DAY), (prior, DAY - timedelta(days=1)),
        ]
    finally:
        app.load_dataset.clear()


def test_weekly_includes_empty_weeks_and_clips_labels(dataset):
    end = DAY + timedelta(days=14)
    _, fig, _, _ = app.weekly(dataset.rows, DAY, end)
    assert list(fig.data[0].y) == [4, 0, 0]
    assert fig.data[0].customdata[0] == "01/09/2026 al 06/09/2026"
    assert fig.data[0].customdata[-1] == "14/09/2026 al 15/09/2026"


def make_screen():
    report = AppTest.from_file(APP_PATH)
    report.secrets["mi_token"] = TEST_KEY
    return report


def test_dashboard_filters_update_cards_and_charts(monkeypatch):
    # AppTest ejecuta app.py como __main__, así que sustituimos la respuesta HTTP.
    grouped = {
        DAY.isoformat(): [asteroid(), asteroid("2", diameter=100, hazardous=False)],
        NEXT_DAY.isoformat(): [asteroid(day=NEXT_DAY), asteroid("3", day=NEXT_DAY, diameter=300)],
    }
    response = Mock(status_code=200)
    response.json.return_value = {"near_earth_objects": grouped}
    empty_response = Mock(status_code=200)
    empty_response.json.return_value = {"near_earth_objects": {}}

    def get(_session, _url, *, params, **kwargs):
        if params["start_date"] == DAY.isoformat():
            return response
        return empty_response

    request = Mock(side_effect=get)
    monkeypatch.setattr(requests.Session, "get", lambda session, url, **kwargs: request(session, url, **kwargs))
    app.st.cache_data.clear()
    try:
        screen = make_screen().run()
        assert not screen.exception
        assert len(screen.metric) == 5
        assert screen.metric[0].value == "4"
        assert len(screen.get("plotly_chart")) == 4
        initial_requests = request.call_count

        screen.date_input[0].set_value((DAY, DAY)).run()
        assert screen.metric[0].value == "2"
        screen.date_input[0].set_value((DAY, NEXT_DAY)).run()
        screen.multiselect[0].set_value(["Pequeño", "Mediano"]).run()
        assert screen.metric[0].value == "3"
        assert "Pequeño concentra" in screen.subheader[1].value
        screen.selectbox[0].select("Potencialmente peligrosos").run()
        assert screen.metric[0].value == "2"
        screen.slider[0].set_value((26.0, 100.0)).run()
        assert screen.metric[0].value == "0"
        assert "No hay aproximaciones" in screen.info[-1].value
        assert not screen.get("plotly_chart")
        assert request.call_count == initial_requests
        assert not screen.exception
    finally:
        app.st.cache_data.clear()


def test_dashboard_missing_token():
    screen = AppTest.from_file(APP_PATH)
    screen.secrets["mi_token"] = ""
    screen.run()
    assert not screen.exception
    assert "mi_token" in screen.error[0].value


def test_dashboard_api_failure_redacts_token(monkeypatch):
    monkeypatch.setattr(requests.Session, "get", Mock(side_effect=requests.RequestException(TEST_KEY)))
    screen = make_screen().run()
    assert not screen.exception
    assert TEST_KEY not in screen.error[0].value
    assert "NASA NeoWs" in screen.error[0].value


def test_dashboard_empty_dataset(monkeypatch):
    response = Mock(status_code=200)
    response.json.return_value = {"near_earth_objects": {}}
    monkeypatch.setattr(requests.Session, "get", Mock(return_value=response))
    screen = make_screen().run()
    assert not screen.exception
    assert "no devolvió aproximaciones válidas" in screen.warning[0].value
