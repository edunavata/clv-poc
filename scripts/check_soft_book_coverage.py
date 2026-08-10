"""Confirma qué soft books candidatos tienen cobertura real en un deporte antes de
fijarlos en config.yaml.

Por qué existe: los slots de bookmaker son gratis hasta 10 por llamada
(coste = len(markets) * ceil(len(bookmakers)/10)), y la curva de eventos disparados por
número de soft books es lineal sin saturación a 4 (docs/presupuesto-creditos.md). Añadir
casas es el único lever que sube el N efectivo sin tocar el presupuesto -- pero una casa
que no cotiza el deporte no aporta ni una fila, y eso no se supone, se mide.

Reporta cobertura por casa como "en cuántos de los N eventos apareció", no solo sí/no: una
casa presente en 2 de 30 eventos es inútil aunque el sí/no diga que existe.

bet365_uk se probó SIN cobertura en scripts/verify_pinnacle.py (Tarea 0) -- no concluye
que esté excluido del tier gratis, solo que no tenía precio en esos 6 eventos. bwin no
existe como bookmaker key en ninguna región (docs/the-odds-api/bookmakers.md).

Uso:
    uv run python scripts/check_soft_book_coverage.py         # pide confirmación
    uv run python scripts/check_soft_book_coverage.py --yes   # sin prompt interactivo
    uv run python scripts/check_soft_book_coverage.py --sport baseball_mlb --books a,b,c
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from client.odds_api import OddsApiClient, OddsApiError  # noqa: E402

SPORT = "soccer_usa_mls"
MARKETS = ["h2h"]
SHARP_BOOK = "pinnacle"
# Las 4 en producción + 5 candidatas retail US para llenar los slots libres. Elegidas a
# priori por ser soft y de alto volumen, NO por rendimiento medido: quedarse con las que
# más disparan sería ajustar el universo de la muestra al resultado.
CANDIDATES = [
    "williamhill",
    "betvictor",
    "winamax_fr",
    "marathonbet",
    "draftkings",
    "fanduel",
    "betmgm",
    "betrivers",
    "espnbet",
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--yes", action="store_true", help="Confirma el gasto real sin preguntar interactivamente."
    )
    parser.add_argument("--sport", default=SPORT, help=f"sport_key a sondear (def. {SPORT}).")
    parser.add_argument(
        "--books", help="Lista separada por comas de casas candidatas (además de la sharp)."
    )
    args = parser.parse_args()

    load_dotenv(REPO_ROOT / ".env")

    try:
        client = OddsApiClient()
    except OddsApiError as exc:
        print(f"ERROR: {exc}")
        return 1

    candidates = args.books.split(",") if args.books else CANDIDATES
    bookmakers = [SHARP_BOOK, *candidates]

    try:
        usage = client.get_usage()
        print(f"Créditos restantes ahora mismo: {usage['remaining']}")

        estimate = client.get_odds(args.sport, markets=MARKETS, bookmakers=bookmakers, dry_run=True)
        print(f"Deporte: {args.sport}")
        print(f"Coste estimado de esta llamada: {estimate['estimated_cost']} crédito(s) real(es).")
        print(f"Bookmakers a probar ({len(bookmakers)}): {bookmakers}")

        if not args.yes:
            answer = input("¿Confirmas gastar este crédito real? [y/N] ").strip().lower()
            if answer != "y":
                print("Cancelado. No se ha gastado ningún crédito.")
                return 0

        result = client.get_odds(args.sport, markets=MARKETS, bookmakers=bookmakers, dry_run=False)
    except OddsApiError as exc:
        print(f"ERROR: {exc}")
        return 1

    events = result["data"]
    per_book = Counter(
        bookmaker["key"] for event in events for bookmaker in event.get("bookmakers", [])
    )

    print(f"\nEventos devueltos: {len(events)}")
    print(f"{'casa':14s} {'eventos':>8s}  cobertura")
    for book in bookmakers:
        seen = per_book.get(book, 0)
        share = seen / len(events) * 100 if events else 0.0
        print(f"{book:14s} {seen:4d}/{len(events):<4d} {share:5.1f}%")

    print(f"\nCréditos usados este mes: {result['requests_used']}")
    print(f"Créditos restantes: {result['requests_remaining']}")

    useful = [c for c in candidates if per_book.get(c, 0) >= 0.5 * len(events)]
    print(f"\nSoft books con cobertura >=50% de los eventos: {useful or '(ninguna)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
