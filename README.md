# NEO Observatory · v1.0.0

Observatorio interactivo de objetos cercanos a la Tierra.

**Ian Azael Hernandez Silva** · Universidad Politécnica de Querétaro · Herramientas de Visualización (IDIA224) · Unidad III

## Ejecución local

El proyecto usa Python 3.14. En Lifelya se verificó con Python 3.14.4.

```bash
cd ~/Proyectos/NEO-Observatory
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/configurar_token.py --archivo "$HOME/Proyectos/API NASA.txt"
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
```

Abre [http://127.0.0.1:8501](http://127.0.0.1:8501). También puedes ejecutar `.venv/bin/python scripts/configurar_token.py` para introducir la llave sin eco. El script escribe `.streamlit/secrets.toml` con permisos `600`. Streamlit lee `st.secrets["mi_token"]`.

## Datos y alcance

El tablero consulta el [feed de NASA NeoWs](https://api.nasa.gov/#asteroids-neows), que ofrece estimaciones de aproximaciones de asteroides. Solicita del 1 de septiembre al 30 de noviembre de 2026 en 13 bloques inclusivos de siete días. Si hay menos de 200 aproximaciones válidas, añade bloques de una semana hacia atrás, hasta alcanzar el mínimo o un máximo de 13 semanas adicionales. Si el límite de extensión resulta insuficiente, muestra cuántos registros consiguió.

Cada fila representa una aproximación de un asteroide a la Tierra. Se valida la fecha contra el grupo y el bloque consultado. Para el instante de deduplicación se prefiere la época en milisegundos y se usa la fecha y hora publicada como alternativa. Con solo la fecha se usa la medianoche UTC como representación del día, de modo que las entradas del mismo objeto y día sin hora se agrupan.

Se descartan las observaciones con cuerpo distinto a la Tierra o sin identificador, fecha, clasificación de peligrosidad, diámetro, velocidad o distancia utilizables. Si falta la magnitud, queda ausente. Si falta el nombre, se muestra «Sin nombre». El total original cuenta los elementos de aproximación antes de la limpieza, incluido un registro descartado por cada objeto cuya lista de aproximaciones esté ausente o vacía.

| Categoría | Diámetro medio estimado |
| --- | --- |
| Muy pequeño | Menos de 25 m |
| Pequeño | De 25 a menos de 100 m |
| Mediano | De 100 a menos de 250 m |
| Grande | De 250 a menos de 1.000 m |
| Muy grande | Desde 1.000 m |

El diámetro medio es el punto medio del intervalo estimado. Los umbrales son convenciones analíticas del proyecto, independientes de las categorías de NASA. La etiqueta «potencialmente peligroso» es una clasificación de NASA y no predice un impacto.

## Tablero y pruebas

`app.py` contiene la consulta, la limpieza y la interfaz Streamlit. Pandas prepara y filtra los registros. NumPy calcula los intervalos del histograma y la correlación de Pearson, que se muestra con al menos tres observaciones y variación en ambas variables. Plotly presenta el histograma, la comparación por tamaño, la dispersión y la evolución semanal. Las semanas empiezan en lunes y el gráfico muestra con cero las semanas sin observaciones.

La caché en memoria dura 24 horas. Los filtros actúan sobre el conjunto validado y actualizan los indicadores y los hallazgos. La caché se vacía al reiniciar el proceso.

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m scripts.validar_nasa
```

Pytest y Streamlit AppTest comprueban la lógica y las interacciones con respuestas controladas. La segunda orden llama a NASA con la llave local y muestra únicamente los conteos agregados.

## Validación local

La consulta real a NASA NeoWs para el periodo del 1 de septiembre al 30 de noviembre de 2026 devolvió **507 registros originales y 507 aproximaciones válidas**, con 0 descartes y 0 duplicados. El resultado corresponde a la validación del tablero con la llave local. La consulta puede cambiar si NASA actualiza su catálogo.

Se verificaron en escritorio las cuatro gráficas, los cinco indicadores y los filtros. Las 35 pruebas automatizadas pasaron con Python 3.14.4 y `pip check` confirmó que las dependencias instaladas son coherentes.

## Publicación

Después de aprobar la validación local, audita el árbol de trabajo, el índice y el historial antes de publicar.

```bash
git check-ignore -v .streamlit/secrets.toml
.venv/bin/python -m scripts.auditar_token
```

Configura el repositorio público `nekoscript-exe/NEO-Observatory` y el punto de entrada `app.py` en [Streamlit Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy). Selecciona Python 3.14 y agrega `mi_token` en Secrets. La fase final incluye verificar el acceso público por datos móviles, capturar el tablero con datos reales y preparar `reporte.pdf` con los enlaces y la interpretación de las cuatro gráficas.
