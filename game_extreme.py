"""Start the standalone game. The old LFS/vJoy bridge is in game_extreme_lfs_legacy.py."""
import argparse
import sys


def main():
    parser = argparse.ArgumentParser(description="Turbo Racers | Alpine Grand Prix")
    parser.add_argument("--auto", action="store_true", help="Go straight to a Grand Prix on autopilot")
    parser.add_argument("--camera", type=int, default=None, choices=range(4),
                        help="Webcam index: 2 = USB Logi C920e on this PC; otherwise use saved setting")
    parser.add_argument("--hands", action="store_true", help="Turn on webcam hand driving at start")
    parser.add_argument("--bench", type=float, metavar="SECONDS",
                        help="Measure FPS: autopilot race for SECONDS, print the result and exit")
    parser.add_argument("--mode", default="gp", choices=("gp", "time", "duel", "mixed"),
                        help="Mode used by --bench")
    parser.add_argument("--size", default="1280x720", help="Window size used by --bench, e.g. 1280x720")
    parser.add_argument("--speed", type=float, default=1., help="With --bench: simulation time multiplier")
    parser.add_argument("--shot", action="append", default=[], metavar="SECONDS:FILE",
                        help="With --bench: save a screenshot at SECONDS into FILE (repeatable)")
    options = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not options.bench:
        from hand_controls import preload
        preload()               # must happen before Panda3D loads its DLLs
    try:
        from alpine_gp import AlpineGP
    except ModuleNotFoundError as error:
        if error.name not in ("panda3d", "direct"):
            raise
        parser.exit(1, "Install the 3D engine with: python -m pip install -r requirements-game.txt\n")
    bench = None
    if options.bench:
        shots = []
        for item in options.shot:
            when, _, path = item.partition(":")
            shots.append((float(when), path))
        bench = {"seconds": options.bench, "mode": options.mode,
                 "size": options.size.replace("x", " "), "shots": sorted(shots), "speed": options.speed}
    AlpineGP(options.auto, options.camera, bench, options.hands).run()


if __name__ == "__main__":
    main()
