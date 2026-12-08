"""NEO Observatory, tablero de aproximaciones de asteroides a la Tierra."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import logging
from time import sleep

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError


API_URL = "https://api.nasa.gov/neo/rest/v1/feed"
START = date(2026, 9, 1)
END = date(2026, 11, 30)
MIN_RECORDS = 200
MAX_EXTRA_WEEKS = 13
TTL_SECONDS = 24 * 60 * 60
SIZES = ("Muy pequeño", "Pequeño", "Mediano", "Grande", "Muy grande")
SIZE_BINS = (0, 25, 100, 250, 1000, np.inf)
COLORS = ("#B9C3D1", "#1C4C9A", "#E69F00", "#56B4E9", "#009E73", "#0072B2")
HAZARDS = {"Todas": None, "Potencialmente peligrosos": True, "No potencialmente peligrosos": False}
COLUMNS = [
    "id", "nombre", "fecha", "instante", "magnitud", "diametro_min", "diametro_max",
    "diametro", "velocidad", "distancia", "peligroso", "cuerpo",
]


class FeedError(Exception):
    """Error con un mensaje fijo y apto para mostrarse en la aplicación."""


@dataclass
class Dataset:
    rows: pd.DataFrame
    start: date
    end: date
    original: int
    duplicates: int

    @property
    def discarded(self):
        return self.original - len(self.rows)


def date_blocks(start, end):
    """Genera intervalos inclusivos de hasta siete días naturales."""
    if start > end:
        raise ValueError("La fecha inicial debe preceder o coincidir con la final.")
    while start <= end:
        last = min(start + timedelta(days=6), end)
        yield start, last
        start = last + timedelta(days=1)


def request_feed(session, start, end, token):
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    params = {"start_date": start.isoformat(), "end_date": end.isoformat(), "api_key": token}

    for attempt in range(3):
        delay = attempt + 1
        try:
            # Los registros DEBUG de urllib3 pueden incluir la cadena de consulta.
            response = session.get(API_URL, params=params, timeout=(5, 20), allow_redirects=False)
        except requests.Timeout:
            message = "NASA NeoWs tardó demasiado en responder."
        except requests.ConnectionError:
            message = "No se pudo establecer una conexión con NASA NeoWs."
        except requests.RequestException:
            raise FeedError("No se pudo completar la consulta a NASA NeoWs.") from None
        else:
            status = response.status_code
            if status == 200:
                try:
                    payload = response.json()
                except ValueError:
                    raise FeedError("NASA NeoWs devolvió un JSON inválido.") from None
                return validate_payload(payload)
            if status in (400, 401, 403):
                raise FeedError(
                    f"NASA NeoWs rechazó la consulta (HTTP {status}). Revisa la llave y sus permisos."
                )
            if status == 429:
                message = "NASA NeoWs alcanzó su límite de consultas (HTTP 429). Intenta más tarde."
                delay = 2
                retry_after = response.headers.get("Retry-After")
                if retry_after and (not retry_after.isascii() or not retry_after.isdecimal()
                                    or len(retry_after) > 1 or int(retry_after) > 2):
                    break
            elif 500 <= status < 600:
                message = f"NASA NeoWs presentó un error de servicio (HTTP {status})."
            else:
                raise FeedError(f"NASA NeoWs devolvió un estado inesperado (HTTP {status}).")
        if attempt < 2:
            sleep(delay)
    raise FeedError(message)


def validate_payload(payload):
    grouped = payload.get("near_earth_objects") if isinstance(payload, dict) else None
    if not isinstance(grouped, dict):
        raise FeedError("La respuesta de NASA NeoWs tiene una estructura inesperada.")
    if any(parse_date(day) is None or not isinstance(items, list) for day, items in grouped.items()):
        raise FeedError("La respuesta de NASA NeoWs contiene grupos de fechas inválidos.")
    count = payload.get("element_count")
    if count is not None and (type(count) is not int or count != sum(map(len, grouped.values()))):
        raise FeedError("El conteo de objetos de NASA NeoWs no coincide con la respuesta.")
    return grouped


def parse_date(value):
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if value == parsed.isoformat():
                return parsed
        except ValueError:
            pass
    return None


def number(value, minimum=None):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not np.isfinite(value) or (minimum is not None and value < minimum):
        return None
    return value


def approach_time(approach, day):
    epoch = approach.get("epoch_date_close_approach")
    if epoch is not None and not isinstance(epoch, bool):
        try:
            timestamp = datetime.fromtimestamp(int(epoch) / 1000, tz=timezone.utc)
            if timestamp.date() == day:
                return timestamp
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    full = approach.get("close_approach_date_full")
    if isinstance(full, str):
        try:
            timestamp = datetime.strptime(full, "%Y-%b-%d %H:%M").replace(tzinfo=timezone.utc)
            if timestamp.date() == day:
                return timestamp
        except ValueError:
            pass
    if epoch is None and not full:
        return datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
    return None


def mapping(value):
    return value if isinstance(value, dict) else {}


def normalize(grouped, start, end):
    """Cuenta intentos de observación y conserva las aproximaciones válidas a la Tierra."""
    rows = []
    original = 0
    for group_day, objects in grouped.items():
        expected_day = parse_date(group_day)
        for item in objects:
            item = mapping(item)
            approaches = item.get("close_approach_data")
            if not isinstance(approaches, list) or not approaches:
                original += 1
                continue
            original += len(approaches)
            identifier = item.get("id")
            hazardous = item.get("is_potentially_hazardous_asteroid")
            if type(identifier) not in (str, int) or not str(identifier).strip() or type(hazardous) is not bool:
                continue
            diameter = mapping(mapping(item.get("estimated_diameter")).get("meters"))
            low = number(diameter.get("estimated_diameter_min"), 0)
            high = number(diameter.get("estimated_diameter_max"), 0)
            if low is None or high is None or not 0 < low <= high:
                continue
            name = item.get("name")
            name = name.strip() if isinstance(name, str) and name.strip() else "Sin nombre"
            for approach in approaches:
                approach = mapping(approach)
                day = parse_date(approach.get("close_approach_date"))
                body = approach.get("orbiting_body")
                if day is None or day != expected_day or not start <= day <= end:
                    continue
                if not isinstance(body, str) or body.strip().casefold() != "earth":
                    continue
                timestamp = approach_time(approach, day)
                speed = number(mapping(approach.get("relative_velocity")).get("kilometers_per_hour"), 0)
                distance = number(mapping(approach.get("miss_distance")).get("kilometers"), 0)
                if timestamp is None or speed is None or distance is None:
                    continue
                rows.append((
                    str(identifier).strip(), name, day, timestamp,
                    number(item.get("absolute_magnitude_h")), low, high,
                    low / 2 + high / 2, speed, distance, hazardous, "Tierra",
                ))

    numeric_columns = ("magnitud", "diametro_min", "diametro_max", "diametro", "velocidad", "distancia")
    frame = pd.DataFrame.from_records(rows, columns=COLUMNS).astype(
        {column: "float64" for column in numeric_columns}
    )
    frame = frame.sort_values("magnitud", na_position="last", kind="stable")
    unique = frame.drop_duplicates(["id", "instante"])
    unique = unique.sort_values(["instante", "id"], ignore_index=True).assign(
        tamaño=lambda data: pd.cut(data["diametro"], SIZE_BINS, labels=SIZES, right=False)
    )
    return Dataset(unique, start, end, original, len(frame) - len(unique))


@st.cache_data(ttl=TTL_SECONDS, show_spinner=False, max_entries=4)
def load_dataset(start, end, token_fingerprint, _token):
    grouped = {}

    def fetch(session, first, last):
        for block_start, block_end in date_blocks(first, last):
            block = request_feed(session, block_start, block_end, _token)
            if any(not block_start <= parse_date(day) <= block_end for day in block):
                raise FeedError("NASA NeoWs devolvió fechas fuera del intervalo solicitado.")
            grouped.update(block)

    with requests.Session() as session:
        fetch(session, start, end)
        data = normalize(grouped, start, end)
        for _ in range(MAX_EXTRA_WEEKS):
            if len(data.rows) >= MIN_RECORDS:
                break
            earlier = data.start - timedelta(days=7)
            fetch(session, earlier, data.start - timedelta(days=1))
            data = normalize(grouped, earlier, end)
    return data


def load_configured_dataset():
    try:
        token = st.secrets["mi_token"]
    except (StreamlitSecretNotFoundError, FileNotFoundError, KeyError, ValueError):
        token = None
    if not isinstance(token, str) or not token.strip():
        raise FeedError("Configura la llave de NASA en los secretos de Streamlit con la propiedad mi_token.")
    token = token.strip()
    if token in {"DEMO_KEY", "AQUI_VA_TU_TOKEN"}:
        raise FeedError("Configura tu llave personal de NASA en la propiedad mi_token.")
    fingerprint = hashlib.sha256(token.encode()).hexdigest()
    return load_dataset(START, END, fingerprint, token)


def filter_rows(frame, start, end, sizes, hazardous, diameter_range):
    mask = (
        frame["fecha"].between(start, end)
        & frame["tamaño"].isin(sizes)
        & frame["diametro"].between(*diameter_range)
    )
    if hazardous is not None:
        mask &= frame["peligroso"].eq(hazardous)
    return frame.loc[mask]


def metrics(frame):
    return {
        "approaches": len(frame),
        "objects": frame["id"].nunique(),
        "mean_speed": None if frame.empty else float(frame["velocidad"].mean()),
        "min_distance": None if frame.empty else float(frame["distancia"].min()),
        "hazardous": frame.loc[frame["peligroso"].eq(True), "id"].nunique(),
    }


def pearson(frame):
    if len(frame) < 3 or min(frame["diametro"].nunique(), frame["velocidad"].nunique()) < 2:
        return None
    value = float(np.corrcoef(frame["diametro"], frame["velocidad"])[0, 1])
    return value if np.isfinite(value) else None


def es_number(value, decimals=0):
    if value is None:
        return "—"
    return f"{value:,.{decimals}f}".translate(str.maketrans(",.", ".,"))


def histogram(frame):
    counts, edges = np.histogram(frame["diametro"], bins="sturges")
    peak = int(counts.argmax())
    max_count = es_number(int(counts[peak]))
    lower = es_number(edges[peak], 2)
    upper = es_number(edges[peak + 1], 2)
    if frame["diametro"].nunique() == 1:
        title = f"Todas las aproximaciones comparten un diámetro de {es_number(frame['diametro'].iloc[0], 2)} m"
    elif (counts == counts[peak]).sum() > 1:
        title = f"Varios intervalos comparten el máximo de {max_count} aproximaciones"
    else:
        title = f"Entre {lower} y {upper} m se agrupan {max_count} aproximaciones"
    # Las barras contiguas representan intervalos numéricos del mismo ancho.
    fig = go.Figure(go.Bar(
        x=(edges[:-1] + edges[1:]) / 2, y=counts, width=np.diff(edges),
        customdata=np.column_stack((edges[:-1], edges[1:])),
        marker_color=[COLORS[1] if count == counts[peak] else COLORS[0] for count in counts],
        hovertemplate="%{customdata[0]:.2f}–%{customdata[1]:.2f} m<br>%{y} aproximaciones<extra></extra>",
    ))
    return title, fig, "Diámetro medio estimado (m)", "Aproximaciones (recuento)"


def size_bars(frame):
    counts = frame["tamaño"].value_counts(sort=False).reindex(SIZES, fill_value=0)
    leaders = counts[counts == counts.max()].index
    count = es_number(counts.max())
    title = (
        f"{leaders[0]} concentra {count} aproximaciones" if len(leaders) == 1
        else f"{len(leaders)} categorías empatan con {count} aproximaciones"
    )
    fig = go.Figure(go.Bar(
        x=counts.index, y=counts, marker_color=[COLORS[1] if size in leaders else COLORS[0] for size in counts.index],
        customdata=("<25 m", "25 a <100 m", "100 a <250 m", "250 a <1.000 m", "≥1.000 m"),
        hovertemplate="%{x} · %{customdata}<br>%{y} aproximaciones<extra></extra>",
    ))
    return title, fig, "Categoría de diámetro medio", "Aproximaciones (recuento)"


def scatter(frame):
    correlation = pearson(frame)
    title = (
        f"Tamaño y velocidad muestran r = {es_number(correlation, 2)}"
        if correlation is not None else "La selección no permite estimar la correlación"
    )
    fig = go.Figure()
    for flag, label, color in (
        (False, "No potencialmente peligroso", COLORS[5]),
        (True, "Potencialmente peligroso", COLORS[2]),
    ):
        part = frame.loc[frame["peligroso"].eq(flag)]
        if part.empty:
            continue
        fig.add_scatter(
            x=part["diametro"], y=part["velocidad"], mode="markers", name=label,
            marker=dict(color=color, opacity=0.78, size=8),
            customdata=np.column_stack((part["nombre"], part["fecha"].astype(str))),
            hovertemplate=(
                "%{customdata[0]} · %{customdata[1]}<br>%{x:.2f} m<br>"
                "%{y:,.0f} km/h<extra>%{fullData.name}</extra>"
            ),
        )
    fig.update_layout(showlegend=len(fig.data) > 1, legend=dict(orientation="h", y=-0.29))
    return title, fig, "Diámetro medio estimado (m)", "Velocidad relativa (km/h)"


def weekly(frame, start, end):
    first_monday = start - timedelta(days=start.weekday())
    weeks = pd.date_range(first_monday, end, freq="W-MON")
    days = pd.to_datetime(frame["fecha"])
    counts = days.groupby(days - pd.to_timedelta(days.dt.day_of_week, unit="D")).size()
    counts = counts.reindex(weeks, fill_value=0)
    peak = counts.idxmax()
    max_count = es_number(counts.max())
    ties = int(counts.eq(counts.max()).sum())
    title = (
        f"La semana del {peak:%d/%m/%Y} alcanza {max_count} aproximaciones"
        if ties == 1 else f"{ties} semanas comparten el máximo de {max_count} aproximaciones"
    )
    coverage = [
        f"{max(day.date(), start):%d/%m/%Y} al {min(day.date() + timedelta(days=6), end):%d/%m/%Y}"
        for day in weeks
    ]
    fig = go.Figure(go.Scatter(
        x=weeks, y=counts, mode="lines+markers", line=dict(color=COLORS[4], width=2.5),
        marker=dict(color=[COLORS[1] if x == counts.max() else COLORS[4] for x in counts], size=8),
        customdata=coverage, hovertemplate="%{customdata}<br>%{y} aproximaciones<extra></extra>",
    ))
    fig.update_xaxes(tickformat="%d/%m/%Y", nticks=6)
    return title, fig, "Semana desde el lunes (fecha)", "Aproximaciones (recuento)"


def render_chart(result, question, note=None):
    title, fig, x_label, y_label = result
    st.subheader(title)
    st.caption(question)
    fig.update_layout(
        template="plotly_white", separators=",.", height=315,
        margin=dict(l=12, r=12, t=10, b=24),
        font=dict(color="#182842"),
        xaxis_title=x_label, yaxis_title=y_label,
    )
    fig.update_xaxes(automargin=True, gridcolor="#E3E9F1")
    fig.update_yaxes(automargin=True, gridcolor="#E3E9F1", rangemode="tozero")
    st.plotly_chart(fig, width="stretch", theme=None, config={"displayModeBar": False})
    if note:
        st.caption(note)


def main():
    st.set_page_config(page_title="NEO Observatory", layout="wide")
    st.title("NEO Observatory")
    st.markdown("Observatorio interactivo de objetos cercanos a la Tierra.")

    try:
        with st.spinner("Consultando NASA NeoWs…"):
            data = load_configured_dataset()
    except FeedError as error:
        st.error(str(error))
        st.stop()

    if data.rows.empty:
        st.warning(f"NASA NeoWs no devolvió aproximaciones válidas. Se descartaron {data.discarded} registros.")
        st.stop()
    if len(data.rows) < MIN_RECORDS:
        st.warning(f"Se obtuvieron {len(data.rows)} aproximaciones válidas tras ampliar el intervalo. Se requieren 200.")
    if data.start != START:
        st.info(f"La consulta se extendió hacia atrás hasta el {data.start:%d/%m/%Y} para buscar al menos 200 registros.")

    with st.sidebar:
        st.header("Filtros")
        period = st.date_input(
            "Rango de fechas", value=(data.start, data.end), min_value=data.start,
            max_value=data.end, format="DD/MM/YYYY",
        )
        sizes = st.multiselect("Categorías de tamaño", SIZES, default=SIZES)
        hazard = st.selectbox("Clasificación de peligrosidad", list(HAZARDS))
        low, high = (float(data.rows["diametro"].min()), float(data.rows["diametro"].max()))
        if low < high:
            diameter = st.slider(
                "Rango de diámetro estimado (m)", min_value=0.0,
                max_value=max(1.0, float(np.ceil(high))), value=(0.0, max(1.0, float(np.ceil(high)))),
                step=0.01, format="%.2f",
            )
        else:
            st.caption(f"Diámetro disponible: {es_number(low, 2)} m")
            diameter = (low, high)
        st.caption("Fuente: NASA NeoWs · Caché de 24 horas")

    if len(period) != 2:
        st.info("Selecciona la fecha inicial y final.")
        st.stop()
    start, end = period
    frame = filter_rows(data.rows, start, end, sizes, HAZARDS[hazard], diameter)
    summary = metrics(frame)
    st.caption(
        f"Consulta del {data.start:%d/%m/%Y} al {data.end:%d/%m/%Y} · "
        f"{es_number(data.original)} registros originales · {es_number(data.discarded)} descartados "
        f"({es_number(data.duplicates)} duplicados) · {es_number(len(data.rows))} válidos"
    )
    cards = (
        ("Total de aproximaciones", es_number(summary["approaches"])),
        ("Asteroides únicos", es_number(summary["objects"])),
        ("Velocidad relativa media", f"{es_number(summary['mean_speed'])} km/h" if not frame.empty else "—"),
        ("Distancia mínima de aproximación", f"{es_number(summary['min_distance'])} km" if not frame.empty else "—"),
        ("Objetos únicos potencialmente peligrosos", es_number(summary["hazardous"])),
    )
    with st.container(key="indicadores"):
        st.html("""
            <style>
            .st-key-indicadores [data-testid="stMetricLabel"] p {
                white-space: normal;
                overflow-wrap: anywhere;
            }
            </style>
        """)
        for column, (label, value) in zip(st.columns(len(cards)), cards):
            column.metric(label, value, border=True)
    if frame.empty:
        st.info("No hay aproximaciones con estos filtros. Ajusta el intervalo o las categorías.")
        st.stop()

    left, right = st.columns(2)
    with left:
        render_chart(histogram(frame), "¿Cómo se distribuyen los tamaños de los asteroides observados?")
    with right:
        render_chart(size_bars(frame), "¿Qué categoría concentra más aproximaciones?")
    left, right = st.columns(2)
    with left:
        render_chart(
            scatter(frame), "¿Existe una relación entre el tamaño y la velocidad?",
            "El coeficiente r de Pearson mide asociación lineal. La correlación no implica causalidad.",
        )
    with right:
        render_chart(
            weekly(frame, start, end), "¿Cómo cambia la cantidad de aproximaciones durante el periodo analizado?",
            "Las semanas sin aproximaciones se muestran con cero. Los extremos del intervalo pueden ser semanas parciales.",
        )
    st.caption(
        "Los tamaños son convenciones del proyecto. La clasificación de potencialmente peligroso "
        "corresponde a NASA y no predice un impacto. Un asteroide puede registrar varias aproximaciones."
    )


if __name__ == "__main__":
    main()
