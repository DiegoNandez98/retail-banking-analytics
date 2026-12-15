from pathlib import Path
from time import perf_counter

import subprocess
import sys


SRC_DIR = Path(__file__).resolve().parent

STEPS = [
    "ingest.py",
    "stage.py",
    "build_marts.py",
    "portfolio_analysis.py"
]


def main():

    start = perf_counter()

    for step in STEPS:

        print(f"\nRunning: {step}", flush=True)

        subprocess.run(
            [sys.executable, str(SRC_DIR / step)],
            check=True
        )

    elapsed = perf_counter() - start

    print("\nPipeline completed successfully.")
    print(f"Total execution time: {elapsed:.2f} seconds")


if __name__ == "__main__":
    main()
    