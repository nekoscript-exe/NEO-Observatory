"""Ejecuta la consulta completa y muestra únicamente el balance de registros."""

from app import MIN_RECORDS, FeedError, load_configured_dataset, metrics


def main():
    try:
        data = load_configured_dataset()
    except FeedError as error:
        print(error)
        return 1

    summary = metrics(data.rows)
    print(f"Intervalo: {data.start:%d/%m/%Y} a {data.end:%d/%m/%Y}")
    print(f"Originales: {data.original}")
    print(f"Descartados: {data.discarded} (duplicados: {data.duplicates})")
    print(f"Aproximaciones válidas: {summary['approaches']}")
    print(f"Asteroides únicos: {summary['objects']}")
    print(f"Asteroides únicos potencialmente peligrosos: {summary['hazardous']}")
    if len(data.rows) < MIN_RECORDS:
        print(f"El conjunto no alcanza el mínimo de {MIN_RECORDS} aproximaciones válidas.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
