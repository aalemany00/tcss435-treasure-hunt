
import csv
import random

from TreasureGridModel import MyGridModel
from bayesian import run_bayesian_episode


# sensor noise settings
NOISE_LEVELS = {
    "Low": (0.05, 0.05),
    "Medium": (0.10, 0.20),
    "High": (0.20, 0.30)
}

# three reproducible grid configurations
GRID_SEEDS = [42, 100, 200]

# ten sensor seeds per grid configuration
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

                history, metrics, final_belief = run_bayesian_episode(
                    grid,
                    start,
                    false_positive_rate=false_positive,
                    false_negative_rate=false_negative,
                    seed=sensor_seed
                )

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
        runs = [
            result for result in results
            if result["noise_level"] == noise_name
        ]

        if not runs:
            continue

        count = len(runs)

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
    results = run_experiments()
    save_results(results)
    print_summary(results)
