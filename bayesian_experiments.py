"""
bayesian_experiments.py -- Assignment 4 experiment runner.

Runs run_bayesian_episode() across the assignment's required combination of
grid configurations and sensor noise levels, and saves/prints the results.
Satisfies the "test under multiple noise levels and at least three grid
configurations" requirement: 3 grid seeds x 3 noise levels x 10 sensor seeds
= 90 total runs.
"""

import csv
import random

from TreasureGridModel import MyGridModel
from bayesian import run_bayesian_episode


# Sensor noise settings: (false_positive_rate, false_negative_rate) per level.
NOISE_LEVELS = {
    "Low": (0.05, 0.05),
    "Medium": (0.10, 0.20),
    "High": (0.20, 0.30)
}

# Three reproducible grid configurations -- re-seeding the global `random`
# module with the same value always regenerates the identical 20x20 grid.
GRID_SEEDS = [42, 100, 200]

# Ten sensor seeds per grid configuration, so each grid is tested against
# ten different sequences of simulated noisy observations.
SENSOR_SEEDS = range(10)


def run_experiments():
    """Run Bayesian experiments on different grids and noise levels."""

    results = []

    for grid_seed in GRID_SEEDS:
        # Generate the same grid whenever this seed is used.
        random.seed(grid_seed)

        model = MyGridModel(20)
        grid = model.grid_copy()
        start = model.start

        print(f"\nTesting grid seed {grid_seed}...")

        for noise_name, (false_positive, false_negative) in NOISE_LEVELS.items():
            for sensor_seed in SENSOR_SEEDS:
                # Same grid, same noise level, different sensor seed -> a
                # different sequence of simulated scan outcomes each run.
                history, metrics, final_belief = run_bayesian_episode(
                    grid,
                    start,
                    false_positive_rate=false_positive,
                    false_negative_rate=false_negative,
                    seed=sensor_seed
                )

                # Flatten the metrics we care about into one CSV-friendly row.
                result = {
                    "grid_seed": grid_seed,
                    "sensor_seed": sensor_seed,
                    "noise_level": noise_name,
                    "false_positive": false_positive,
                    "false_negative": false_negative,
                    "treasures_total": metrics["treasures_total"],
                    "treasures_found": metrics["treasures_found"],
                    "accuracy": metrics["localization_accuracy"],
                    "scans": metrics["scans"],
                    "moves": metrics["moves"],
                    "initial_entropy": metrics["initial_entropy"],
                    "final_entropy": metrics["entropy"],
                    "runtime": metrics["runtime"],
                    "traps_triggered": metrics["traps_triggered"],
                    "leaderboard_score": metrics["cumulative_score"]
                }

                results.append(result)

                # Live progress line so a long run isn't silent.
                print(
                    f"  {noise_name} | Sensor seed {sensor_seed} | "
                    f"Found: {metrics['treasures_found']}/{metrics['treasures_total']} | "
                    f"Scans: {metrics['scans']} | "
                    f"Moves: {metrics['moves']}"
                )

    return results


def save_results(results):
    """Save individual experiment results to a CSV file"""

    if not results:
        print("No experiment results to save.")
        return

    filename = "bayesian_results.csv"

    # Use the first result's keys as the column headers, since every result
    # dict has the same shape.
    with open(filename, "w", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=results[0].keys()
        )
        writer.writeheader()
        writer.writerows(results)

    print(f"\nSaved {len(results)} runs to {filename}")

def print_summary(results):
    """Print average results for each sensor noise level"""

    print("\nBayesian Experiment Summary")
    print("-" * 95)

    for noise_name in NOISE_LEVELS:
        # Filter down to just this noise level's runs (across all 3 grids
        # and all 10 sensor seeds) before averaging.
        runs = [
            result for result in results
            if result["noise_level"] == noise_name
        ]

        if not runs:
            continue

        count = len(runs)

        # Simple arithmetic mean across every run at this noise level --
        # these are the numbers reported in the README's experiment table.
        avg_accuracy = sum(r["accuracy"] for r in runs) / count
        avg_scans = sum(r["scans"] for r in runs) / count
        avg_moves = sum(r["moves"] for r in runs) / count
        avg_entropy = sum(r["final_entropy"] for r in runs) / count
        avg_score = sum(r["leaderboard_score"] for r in runs) / count

        print(
            f"{noise_name:8} | "
            f"Accuracy: {avg_accuracy:.1%} | "
            f"Scans: {avg_scans:.1f} | "
            f"Moves: {avg_moves:.1f} | "
            f"Entropy: {avg_entropy:.2f} | "
            f"Score: {avg_score:.2f}"
        )


if __name__ == "__main__":
    # Run everything, save the raw per-run data, then print the averaged
    # summary table -- this is what "python bayesian_experiments.py"
    # (the README's "Reproducing Experiments" command) does end to end.
    results = run_experiments()
    save_results(results)
    print_summary(results)
