"""Count rejections and agent failures by role, pooled over headless results files."""
import argparse
import math
import os
import random
import re
from collections import Counter

from steps_summary import load_results, role_of

SAMPLE_SIZE = 100
SAMPLE_SEED = 0
SAMPLE_FILE = "rationales_to_check.txt"
Z = 1.959964  # For a 95% interval

BUS_REJECTION = re.compile(r"Rejecting bus \d+ due to (\w+)$")
CANCEL_REJECTION = re.compile(r"Rejecting cancellation due to (\w+)$")
# The arguments can hold any text, including "->", so the line has to start with a tool name
IHSA_TOOL = re.compile(r"(?:cancel_trip|remove_bus|withdraw_bus|step_asa)\(.*\) -> (\w+)$", re.DOTALL)


def classify(role: str, message: str) -> str | None:
    """What kind of failure a log line reports, or None if it is not one."""
    if match := BUS_REJECTION.match(message):
        return f"bus rejected: {match[1]}"
    if match := CANCEL_REJECTION.match(message):
        return f"cancellation rejected: {match[1]}"
    if role == "IHSA" and (match := IHSA_TOOL.match(message)):
        return None if match[1] == "done" else f"tool rejected: {match[1]}"
    if message.startswith("Tool limit"):
        return "tool limit reached"
    if message.startswith("Agent error, retrying"):
        return "agent error, retried"
    if message.startswith("Agent error, giving up"):
        return "agent error, gave up"
    if message.startswith("Giving up on trip"):
        return "gave up on trip"
    return None


def wilson(k: int, n: int) -> tuple[float, float]:
    """The 95% Wilson score interval for k out of n."""
    p = k / n
    scale = 1 + Z * Z / n
    centre = (p + Z * Z / (2 * n)) / scale
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / scale
    return max(0.0, centre - half), min(1.0, centre + half)


def describe(k: int, n: int) -> str:
    if k > n:  # Not a proportion of the steps, as one step can log several lines, and a failed step is not counted
        return str(k)
    low, high = wilson(k, n)
    return f"{k}/{n} = {k / n:.1%} (95% {low:.1%} to {high:.1%})"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", help='a glob of results .json files, in quotes, such as "results/*.json"')
    args = parser.parse_args()

    steps: Counter[str] = Counter()
    failures: Counter[tuple[str, str]] = Counter()  # (role, kind)
    answers: list[tuple[str, str, str]] = []  # (file name, time, ASA answer)
    for path, data in load_results(args.results):
        steps.update(role_of(step["agent"]) for step in data["steps"])
        for entry in data["agent_log"]:
            role, message = role_of(entry["agent"]), entry["message"]
            if kind := classify(role, message):
                failures[role, kind] += 1
            if role == "ASA" and message.startswith("trip_id="):
                answers.append((os.path.basename(path), entry["time"], message))

    def report(title: str, clashes: bool):
        print(title)
        rows = [(role, kind, k) for (role, kind), k in sorted(failures.items())
                if kind.endswith("BusConflict") == clashes]
        for role, kind, k in rows:
            print(f"  {role:<6}{kind:<45}{describe(k, steps[role])}")
        if not rows:
            print("  none")

    print("Steps:", ", ".join(f"{role} {n}" for role, n in sorted(steps.items())) or "none")
    report("Failures:", clashes=False)
    report("Concurrency clashes (not model errors):", clashes=True)

    sample = random.Random(SAMPLE_SEED).sample(answers, min(SAMPLE_SIZE, len(answers)))
    with open(SAMPLE_FILE, "w", encoding="utf-8") as f:
        for name, time, answer in sample:
            f.write(f"{name} {time}\n{answer}\n\n")
    print(f"Saved {len(sample)} of {len(answers)} ASA answers to {SAMPLE_FILE}")


if __name__ == "__main__":
    main()
