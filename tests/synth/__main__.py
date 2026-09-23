import argparse
import time
from pathlib import Path

from tests.synth.generator import Config, generate


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m tests.synth",
        description="Synthetische Pathifier-Daten erzeugen (Library + Garmin-FIT).",
    )
    parser.add_argument("--out", type=Path, required=True, help="Zielverzeichnis (wie /data)")
    parser.add_argument("--user", default="admin")
    parser.add_argument("--tracks", type=int, default=1000)
    parser.add_argument("--activities", type=int, default=5000)
    parser.add_argument("--pois", type=int, default=500)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--interval", type=float, default=5.0, help="Sekunden pro Trackpunkt")
    parser.add_argument("--jobs", type=int, default=None, help="Prozesse (Default: alle Kerne)")
    parser.add_argument("--no-syncthing-noise", action="store_true")
    args = parser.parse_args()

    cfg = Config(
        out=args.out.resolve(),
        user=args.user,
        tracks=args.tracks,
        activities=args.activities,
        pois=args.pois,
        seed=args.seed,
        interval_s=args.interval,
        syncthing_noise=not args.no_syncthing_noise,
    )
    started = time.monotonic()
    summary = generate(cfg, jobs=args.jobs)
    print(f"Fertig in {time.monotonic() - started:.1f} s → {cfg.out}")
    print(
        f"  Library: {summary.library_files} Dateien, {summary.library_tracks} Tracks "
        f"(davon {summary.duplicates} Duplikate von Garmin-Aktivitäten), "
        f"{summary.library_pois} POIs"
    )
    print(f"  Garmin:  {summary.fit_files} FIT-Aktivitäten (davon {summary.commutes} Pendeln)")
    if summary.noise_files:
        print(f"  Syncthing-Rauschen: {', '.join(summary.noise_files)}")


if __name__ == "__main__":
    main()
