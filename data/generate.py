"""Generate the simulated plant data in this folder. Everything here is invented: no real factory, machine or product.

The story hidden in the data, for an agent to find: on the morning of 2026-01-15 the vacuum on nozzle 7 of line L1
decays from about 09:00. Mispicks rise, work order WO-1003 loses yield on MISSING parts, and the line stops twice.
Later that day an ordinary solder-paste problem on L2 adds BRIDGE defects that have nothing to do with it.

Run: python data/generate.py   (standard library only, fixed seed, same bytes every time)
"""

import csv
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
START = datetime(2026, 1, 15, 6, 0, tzinfo=UTC)
MINUTES = 480  # one eight-hour shift

SIGNALS = [
    # name, unit, low, high, description
    (
        "L1.Placer.Nozzle07.VacuumKPa",
        "kPa",
        -95.0,
        -70.0,
        "Vacuum at nozzle 7 while holding a part; closer to 0 is weaker",
    ),
    (
        "L1.Placer.Nozzle08.VacuumKPa",
        "kPa",
        -95.0,
        -70.0,
        "Vacuum at nozzle 8 while holding a part; closer to 0 is weaker",
    ),
    ("L1.Placer.MispicksPerMinute", "1/min", 0.0, 4.0, "Failed pick-ups per minute, all nozzles"),
    ("L1.Placer.PlacementsPerMinute", "1/min", 300.0, 700.0, "Parts placed per minute"),
    ("L1.Oven.Zone5TempC", "degC", 238.0, 250.0, "Reflow oven peak zone temperature"),
    ("L2.Printer.SqueegeePressureN", "N", 45.0, 60.0, "Solder paste printer squeegee pressure"),
]
RECIPE = {"node": "L1.Placer.RecipeSpeedPercent", "value": 100.0}  # writable in the plant, deliberately not exposed


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def signals(rng: random.Random) -> list[list]:
    rows = []
    for m in range(MINUTES):
        decay = min(1.0, max(0.0, (m - 180) / 120))  # starts at 09:00, full effect at 11:00
        fixed = m >= 345  # nozzle cleaned during the 11:45 stop
        decay = 0.0 if fixed else decay
        stopped = 288 <= m < 300 or 330 <= m < 345
        vac7 = -84 + 26 * decay + rng.gauss(0, 0.8)
        vac8 = -84 + rng.gauss(0, 0.8)
        mis = 0 if stopped else max(0, round(1.2 + 11 * decay + rng.gauss(0, 0.7)))
        place = 0 if stopped else round(560 - 6 * mis + rng.gauss(0, 6))
        oven = 244 + rng.gauss(0, 0.6)
        squeegee = (52 if m < 390 else 41) + rng.gauss(0, 0.7)
        rows.append(
            [
                iso(START + timedelta(minutes=m)),
                f"{vac7:.1f}",
                f"{vac8:.1f}",
                mis,
                place,
                f"{oven:.1f}",
                f"{squeegee:.1f}",
            ]
        )
    return rows


def work_orders() -> list[list]:
    # id, line, product, status, start minute, end minute (None = still running), planned quantity
    plan = [
        ("WO-1001", "L1", "CTRL-A", "completed", 0, 90, 400),
        ("WO-1002", "L1", "CTRL-B", "completed", 95, 200, 420),
        ("WO-1003", "L1", "CTRL-A", "completed", 205, 330, 480),
        ("WO-1004", "L1", "CTRL-B", "completed", 345, 450, 420),
        ("WO-1005", "L1", "CTRL-A", "running", 455, None, 400),
        ("WO-2001", "L2", "PSU-C", "completed", 0, 180, 300),
        ("WO-2002", "L2", "PSU-C", "completed", 185, 380, 300),
        ("WO-2003", "L2", "PSU-D", "running", 385, None, 300),
        ("WO-2004", "L2", "PSU-D", "planned", None, None, 250),
    ]
    at = lambda m: "" if m is None else iso(START + timedelta(minutes=m))
    return [[i, line, p, s, at(a), at(b), q] for i, line, p, s, a, b, q in plan]


def inspections(rng: random.Random) -> list[list]:
    """One row per inspected board. A failed board has one defect with its station and component position."""
    mix = {  # work order: (boards inspected, first minute, last minute, [(defect, station, position, count)])
        "WO-1001": (
            400,
            5,
            90,
            [("MISSING", "PLACER", "R12", 2), ("BRIDGE", "PRINTER", "U3", 3), ("TOMBSTONE", "OVEN", "C8", 1)],
        ),
        "WO-1002": (
            420,
            100,
            200,
            [("MISSING", "PLACER", "C21", 3), ("BRIDGE", "PRINTER", "U3", 2), ("SHIFTED", "PLACER", "R12", 2)],
        ),
        "WO-1003": (
            480,
            210,
            330,
            [
                ("MISSING", "PLACER", "C21", 31),
                ("SHIFTED", "PLACER", "C21", 9),
                ("BRIDGE", "PRINTER", "U3", 3),
                ("TOMBSTONE", "OVEN", "C8", 1),
            ],
        ),
        "WO-1004": (420, 350, 450, [("MISSING", "PLACER", "R12", 2), ("BRIDGE", "PRINTER", "U3", 3)]),
        "WO-1005": (90, 460, 479, [("BRIDGE", "PRINTER", "U3", 1)]),
        "WO-2001": (300, 5, 180, [("BRIDGE", "PRINTER", "Q2", 4), ("MISSING", "PLACER", "L1", 1)]),
        "WO-2002": (300, 190, 380, [("BRIDGE", "PRINTER", "Q2", 3), ("TOMBSTONE", "OVEN", "C4", 2)]),
        "WO-2003": (140, 390, 479, [("BRIDGE", "PRINTER", "Q2", 14), ("MISSING", "PLACER", "L1", 1)]),
    }
    rows = []
    for wo, (n, first, last, defects) in mix.items():
        failed = [(d, s, p) for d, s, p, count in defects for _ in range(count)]
        slots = dict(zip(sorted(rng.sample(range(n), len(failed))), rng.sample(failed, len(failed))))
        for k in range(n):
            t = START + timedelta(seconds=round(first * 60 + (last - first) * 60 * k / n))
            d = slots.get(k)
            rows.append([f"{wo}-{k + 1:04d}", wo, iso(t), "fail" if d else "pass", *(d or ("", "", ""))])
    return rows


DOWNTIME = [
    ("L1", 288, 300, "PLACER", "MISPICK_ALARM", "Repeated pick-up errors, feeder reseated, restarted"),
    ("L1", 330, 345, "PLACER", "MISPICK_ALARM", "Repeated pick-up errors, nozzle 7 cleaned and filter replaced"),
    ("L1", 90, 95, "LINE", "CHANGEOVER", "CTRL-A to CTRL-B"),
    ("L1", 200, 205, "LINE", "CHANGEOVER", "CTRL-B to CTRL-A"),
    ("L1", 450, 455, "LINE", "CHANGEOVER", "CTRL-B to CTRL-A"),
    ("L2", 180, 185, "LINE", "CHANGEOVER", "Paste refill"),
    ("L2", 380, 385, "LINE", "CHANGEOVER", "PSU-C to PSU-D"),
]


def write(path: Path, header: list[str], rows: list[list]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def main() -> None:
    rng = random.Random(20260115)
    names = [s[0] for s in SIGNALS]
    write(HERE / "signals" / "trace.csv", ["timestamp", *names], signals(rng))
    config = {
        "signals": [
            {"name": n, "node_id": f"ns=2;s={n}", "unit": u, "low": lo, "high": hi, "description": d}
            for n, u, lo, hi, d in SIGNALS
        ],
    }
    (HERE / "signals" / "allowlist.json").write_text(
        json.dumps(config, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    (HERE / "signals" / "hidden.json").write_text(json.dumps(RECIPE, indent=2) + "\n", encoding="utf-8", newline="\n")
    write(
        HERE / "mes" / "work_orders.csv",
        ["id", "line", "product", "status", "started_at", "ended_at", "planned_qty"],
        work_orders(),
    )
    write(
        HERE / "mes" / "inspections.csv",
        ["board_id", "work_order", "inspected_at", "result", "defect", "station", "position"],
        inspections(rng),
    )
    at = lambda m: iso(START + timedelta(minutes=m))
    write(
        HERE / "mes" / "downtime.csv",
        ["line", "started_at", "ended_at", "station", "reason", "note"],
        [[line, at(a), at(b), s, r, n] for line, a, b, s, r, n in sorted(DOWNTIME, key=lambda d: (d[0], d[1]))],
    )


if __name__ == "__main__":
    main()
