"""Print how long agent steps took, by role, pooled over headless results files."""
import argparse
import glob
import json
import re
from typing import Any

import numpy as np


def role_of(agent: str) -> str:
    """ASA_0 to ASA_3 are all "ASA", and the same for any other numbered agent."""
    return re.sub(r"_\d+$", "", agent)


def load_results(pattern: str) -> list[tuple[str, dict[str, Any]]]:
    """Read every results file matching the glob, stopping if any of them has no steps."""
    paths = sorted(glob.glob(pattern, recursive=True))
    if not paths:
        raise SystemExit(f"No files match {pattern}")
    files = []
    for path in paths:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if "steps" not in data:
            raise SystemExit(f'{path} has no "steps", so it is not a results file, or was made before steps were '
                             "recorded. Run it again, or leave it out.")
        files.append((path, data))
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", help='a glob of results .json files, in quotes, such as "results/*.json"')
    args = parser.parse_args()

    seconds: dict[str, list[float]] = {}
    for _, data in load_results(args.results):
        for step in data["steps"]:
            seconds.setdefault(role_of(step["agent"]), []).append(step["seconds"])

    print(f"{'role':<8}{'n':>7}{'median s':>11}{'p95 s':>11}{'max s':>11}")
    for role, values in sorted(seconds.items()):
        print(f"{role:<8}{len(values):>7}{np.median(values):>11.3f}{np.percentile(values, 95):>11.3f}"
              f"{max(values):>11.3f}")


if __name__ == "__main__":
    main()
