"""
bayesian.py -- Bayesian belief module for the Treasure Hunt project (Assignment 4).

Maintains an independent P(treasure at cell) belief for every non-wall cell on
the grid, updated from noisy single-cell scans using Bayes' rule. Standalone
and importable: it only depends on TreasureGridModel's cell-type constants,
not on the GUI or any search/adversarial code.

Sensor model (with false-positive rate FPR and false-negative rate FNR):
    Actual treasure:     P(yes) = 1 - FNR,  P(no) = FNR
    Actual no treasure:  P(yes) = FPR,      P(no) = 1 - FPR

The default medium-noise setting is FPR=0.10 and FNR=0.20.

    belief = initialize_belief(grid)
    observation = simulate_observation(actual_grid, cell, fp_rate, fn_rate, rng)
    belief = update_belief(belief, cell, observation, fp_rate, fn_rate)
    best_cells = get_top_k_cells(belief, k=3, grid=grid)
    uncertainty = entropy(belief)
"""

import time
import numpy as np
from TreasureGridModel import STATIC_WALL, TREASURE, TRAP
from search import bfs, a_star


def initialize_belief(grid, prior_treasure_count=3):
    """
    Build a uniform starting belief: every non-wall cell gets the same prior
    probability of holding a treasure, based on the expected number of
    treasures on the grid (the assignment's range is 2-4, so 3 is a
    reasonable default). Wall cells are fixed at 0 and never updated, since a
    treasure can't be placed on a wall.
    """
    walkable_mask = grid != STATIC_WALL
    walkable_count = int(np.count_nonzero(walkable_mask))
    uniform_prior = prior_treasure_count / walkable_count if walkable_count else 0.0

    belief = np.full(grid.shape, uniform_prior, dtype=float)
    belief[~walkable_mask] = 0.0
    return belief


def simulate_observation(actual_grid, cell, false_positive_rate, false_negative_rate, rng):
    """
    Simulate a single noisy scan of `cell` against the TRUE grid (ground
    truth). Returns True ("sensor says treasure present") or False.
    """
    row, col = cell
    actual_has_treasure = actual_grid[row, col] == TREASURE

    if actual_has_treasure:
        return rng.random() >= false_negative_rate  # true positive, unless a false negative occurs
    else:
        return rng.random() < false_positive_rate  # true negative, unless a false positive occurs


def update_belief(belief, cell, observation, false_positive_rate, false_negative_rate):
    """
    Apply one Bayesian update to `belief` at `cell`, given a noisy
    True/False observation. Returns a NEW belief array rather than mutating
    the one passed in, so callers can keep the full history if they want.

        P(treasure | obs) = P(obs | treasure) * P(treasure)
                             ---------------------------------------------------------------
                             P(obs | treasure) * P(treasure) + P(obs | no treasure) * P(no treasure)

    Calling this again on the same cell with a new observation reuses the
    previous posterior as the new prior, which is how multiple observations
    over time are handled.
    """
    row, col = cell
    prior = belief[row, col]

    if observation:
        likelihood_treasure = 1.0 - false_negative_rate  # P(sensor says yes | treasure)
        likelihood_no_treasure = false_positive_rate  # P(sensor says yes | no treasure)
    else:
        likelihood_treasure = false_negative_rate  # P(sensor says no | treasure)
        likelihood_no_treasure = 1.0 - false_positive_rate  # P(sensor says no | no treasure)

    numerator = likelihood_treasure * prior
    denominator = numerator + likelihood_no_treasure * (1 - prior)

    new_belief = belief.copy()
    new_belief[row, col] = numerator / denominator if denominator > 0 else prior
    return new_belief


def get_top_k_cells(belief, k=1, grid=None):
    """
    Return the k (row, col) cells with the highest belief, highest first.
    If `grid` is given, wall cells are excluded (they should already be 0,
    but this guards against a belief array built without that applied).
    """
    mask = np.ones(belief.shape, dtype=bool)
    if grid is not None:
        mask = grid != STATIC_WALL

    masked_belief = np.where(mask, belief, -np.inf)
    if k == 1:
        # argmax is O(n) vs argsort's O(n log n); this is called once per
        # scan in the hot exploration loop, so the difference matters.
        index = int(np.argmax(masked_belief))
        return [tuple(int(i) for i in np.unravel_index(index, belief.shape))]
    flat_indices = np.argsort(masked_belief.ravel())[::-1][:k]
    return [tuple(int(i) for i in np.unravel_index(index, belief.shape)) for index in flat_indices]


def entropy(belief):
    """
    Shannon entropy of the belief, treating each cell's (treasure, no
    treasure) probability as an independent binary distribution and summing
    their entropies. Lower entropy means the belief is more concentrated
    (closer to certainty) -- this is the "belief convergence" metric the
    assignment asks for.
    """
    probabilities = belief[(belief > 0) & (belief < 1)]
    if probabilities.size == 0:
        return 0.0
    per_cell_entropy = -(probabilities * np.log2(probabilities) +
                          (1 - probabilities) * np.log2(1 - probabilities))
    return float(np.sum(per_cell_entropy))


def validate_sensor_rates(false_positive_rate, false_negative_rate):
    """Reject invalid probabilities before a run starts."""
    if not 0.0 <= false_positive_rate <= 1.0:
        raise ValueError("False-positive rate must be between 0 and 1.")
    if not 0.0 <= false_negative_rate <= 1.0:
        raise ValueError("False-negative rate must be between 0 and 1.")


def choose_target_with_astar(grid, current, belief, scanned, walkable, candidate_pool=12):
    """
    Bonus targeting strategy: combine inference (belief) with search (A*).

    Ranking unscanned cells by belief / (1 + Manhattan distance) -- the
    default strategy -- can pick a cell that LOOKS close but is actually far
    once walls force a detour, since Manhattan distance ignores obstacles.
    This picks the `candidate_pool` highest-belief unscanned cells, runs a
    real wall-aware A* search to each one, and ranks them by
    belief / (1 + true path cost) instead. Returns (target, path), where
    `path` is the already-computed A* path to `target` (or (None, None) if
    no unscanned cell has any belief or is reachable).
    """
    unscanned_by_belief = sorted(
        (position for position in walkable if position not in scanned),
        key=lambda position: belief[position],
        reverse=True
    )[:candidate_pool]

    if not unscanned_by_belief:
        return None, None

    best_target, best_path, best_utility = None, None, -1.0
    for position in unscanned_by_belief:
        path, _, _ = a_star(grid, current, position)
        if not path:
            continue
        path_cost = len(path) - 1
        utility = belief[position] / (1.0 + path_cost)
        if utility > best_utility:
            best_target, best_path, best_utility = position, path, utility

    return best_target, best_path


def run_bayesian_episode(grid, start, false_positive_rate=0.10,
                         false_negative_rate=0.20, seed=None, scan_radius=2,
                         target_strategy="manhattan"):
    """
    Run one belief-guided exploration episode.

    The detector scans one cell at a time within Manhattan scan_radius.
    A positive reading makes the agent travel to that cell; a negative
    reading lowers its belief. When no unscanned cell is in sensor range,
    the agent picks its next destination using `target_strategy`:
      - "manhattan" (default): rank unscanned cells by belief / (1 + Manhattan
        distance) -- cheap, but can misjudge distance around walls.
      - "astar": bonus strategy that ranks the highest-belief candidates by
        real wall-aware A* path cost instead (see choose_target_with_astar).
    Physical arrival at a real treasure collects it.

    Returns (history, metrics, final_belief). Each history item is a dict
    describing one scan or movement, suitable for GUI animation.
    """
    if target_strategy not in ("manhattan", "astar"):
        raise ValueError("target_strategy must be 'manhattan' or 'astar'.")
    validate_sensor_rates(false_positive_rate, false_negative_rate)
    if scan_radius < 0:
        raise ValueError("Scan radius cannot be negative.")

    rng = np.random.default_rng(seed)
    actual_grid = np.array(grid, copy=True)
    belief = initialize_belief(actual_grid)
    initial_entropy = entropy(belief)
    original_treasures = set()
    for row in range(actual_grid.shape[0]):
        for col in range(actual_grid.shape[1]):
            if actual_grid[row, col] == TREASURE:
                original_treasures.add((row, col))

    remaining_treasures = set(original_treasures)
    walkable = []
    for row in range(actual_grid.shape[0]):
        for col in range(actual_grid.shape[1]):
            if actual_grid[row, col] != STATIC_WALL:
                walkable.append((row, col))

    current = tuple(start)
    scanned = set()
    history = []
    scans = 0
    moves = 0
    traps_triggered = 0
    started = time.perf_counter()
    max_steps = actual_grid.shape[0] * actual_grid.shape[1] * 4

    # Cache for the Manhattan-strategy fallback path: a sub-path of a
    # shortest path is itself a shortest path, so if the chosen target
    # hasn't changed since last step, the remainder of the previously
    # computed path is exactly what a fresh BFS would return -- reusing it
    # skips a redundant BFS call without changing any decision.
    cached_fallback_target = None
    cached_fallback_path = None

    scans_to_first_treasure = None

    def collect_if_present(position):
        nonlocal scans_to_first_treasure
        if position in remaining_treasures:
            remaining_treasures.remove(position)
            belief[position] = 0.0
            if scans_to_first_treasure is None:
                scans_to_first_treasure = scans
            history.append({
                "type": "collect", "position": position,
                "remaining": len(remaining_treasures)
            })

    collect_if_present(current)

    n_rows, n_cols = actual_grid.shape

    while remaining_treasures and len(history) < max_steps:
        # First scan the highest-belief unscanned cell within sensor range.
        # Enumerate only the handful of cells within scan_radius directly,
        # instead of scanning every walkable cell on the grid each step --
        # this was previously the dominant per-step cost (O(grid size) per
        # step instead of O(scan_radius^2)).
        nearby = []
        row0, col0 = current
        for d_row in range(-scan_radius, scan_radius + 1):
            remaining_span = scan_radius - abs(d_row)
            for d_col in range(-remaining_span, remaining_span + 1):
                position = (row0 + d_row, col0 + d_col)
                if not (0 <= position[0] < n_rows and 0 <= position[1] < n_cols):
                    continue
                if actual_grid[position] == STATIC_WALL:
                    continue
                if position in scanned:
                    continue
                nearby.append((position, abs(d_row) + abs(d_col)))

        if nearby:
            nearby.sort(key=lambda item: (-belief[item[0]], item[1], item[0]))
            scan_cell = nearby[0][0]
            observation = simulate_observation(
                actual_grid, scan_cell, false_positive_rate,
                false_negative_rate, rng
            )
            belief = update_belief(
                belief, scan_cell, observation,
                false_positive_rate, false_negative_rate
            )
            scanned.add(scan_cell)
            scans += 1
            top_cell = get_top_k_cells(belief, 1, grid=actual_grid)[0]
            history.append({
                "type": "scan", "position": scan_cell,
                "observation": observation,
                "probability": float(belief[scan_cell]),
                "entropy": entropy(belief),
                "highest_belief_cell": top_cell,
                "highest_belief_value": float(belief[top_cell])
            })

            if observation and scan_cell != current:
                path, _, _ = bfs(actual_grid, current, scan_cell)
                if path and len(path) > 1:
                    for next_position in path[1:]:
                        current = next_position
                        moves += 1
                        if actual_grid[current] == TRAP:
                            traps_triggered += 1
                        history.append({
                            "type": "move", "position": current,
                            "moves": moves
                        })
                        collect_if_present(current)
                        if current in original_treasures and current not in remaining_treasures:
                            break
            continue

        # No unscanned cell is close enough. Pick the next destination using
        # the selected targeting strategy.
        if target_strategy == "astar":
            target, path = choose_target_with_astar(actual_grid, current, belief, scanned, walkable)
            if target is None:
                break
        else:
            # Default: rank by belief / (1 + Manhattan distance), a cheap
            # expected-utility cost that ignores walls. Single pass instead
            # of building a full candidate list and sorting it (only the
            # best candidate is ever used) -- the >= comparison replicates
            # sorted(..., reverse=True)[0]'s tie-break exactly: Python's
            # stable sort keeps tied elements in input order, and reversing
            # the whole sorted list means the LAST tied candidate (in
            # `walkable` order) wins, which is what overwriting on >= gives.
            best_key = None
            target = None
            any_candidate = False
            for position in walkable:
                if position in scanned:
                    continue
                any_candidate = True
                distance = abs(position[0] - current[0]) + abs(position[1] - current[1])
                utility = belief[position] / (1.0 + distance)
                key = (utility, belief[position], -distance)
                if best_key is None or key >= best_key:
                    best_key = key
                    target = position

            if not any_candidate:
                break

            if (target == cached_fallback_target and cached_fallback_path
                    and cached_fallback_path[0] == current):
                path = cached_fallback_path
            else:
                path, _, _ = bfs(actual_grid, current, target)

        if not path or len(path) < 2:
            scanned.add(target)
            cached_fallback_target = None
            cached_fallback_path = None
            continue

        if target_strategy != "astar":
            cached_fallback_target = target
            cached_fallback_path = path[1:]

        # Move one step, then re-evaluate which cells are in sensor range.
        current = path[1]
        moves += 1
        if actual_grid[current] == TRAP:
            traps_triggered += 1
        history.append({"type": "move", "position": current, "moves": moves})
        collect_if_present(current)

    runtime = time.perf_counter() - started
    treasures_found = len(original_treasures) - len(remaining_treasures)
    localization_accuracy = (
        treasures_found / len(original_treasures) if original_treasures else 1.0
    )
    # Course leaderboard formula:
    # (treasures * 10) - (traps * 5) - (moves / 2) - (seconds / 2)
    cumulative_score = (
        treasures_found * 10 - traps_triggered * 5 - moves / 2 - runtime / 2
    )

    metrics = {
        "treasures_total": len(original_treasures),
        "treasures_found": treasures_found,
        "localization_accuracy": localization_accuracy,
        "scans": scans,
        "moves": moves,
        "traps_triggered": traps_triggered,
        "runtime": runtime,
        "initial_entropy": initial_entropy,
        "entropy": entropy(belief),
        "entropy_history": [
            item["entropy"] for item in history if item["type"] == "scan"
        ],
        "highest_belief_cell_per_scan": [
            (item["highest_belief_cell"], item["highest_belief_value"])
            for item in history if item["type"] == "scan"
        ],
        "scans_to_first_treasure": scans_to_first_treasure,
        "cumulative_score": cumulative_score,
        "found_all": len(remaining_treasures) == 0,
        "false_positive_rate": false_positive_rate,
        "false_negative_rate": false_negative_rate,
        "seed": seed,
        "target_strategy": target_strategy
    }
    return history, metrics, belief


def run_bayesian_experiments(grid_configs, start=(0, 0), noise_levels=None):
    """
    Evaluate each supplied grid under low, medium, and high sensor noise.
    grid_configs is a list of (grid, seed) pairs; use at least three pairs
    for the assignment's three-configuration requirement.
    """
    if noise_levels is None:
        noise_levels = {
            "Low": (0.05, 0.10),
            "Medium": (0.10, 0.20),
            "High": (0.25, 0.35)
        }

    results = []
    for config_index, config in enumerate(grid_configs):
        grid, seed = config
        for noise_name, rates in noise_levels.items():
            history, metrics, _ = run_bayesian_episode(
                grid, start,
                false_positive_rate=rates[0],
                false_negative_rate=rates[1],
                seed=seed
            )
            result = dict(metrics)
            result["configuration"] = config_index + 1
            result["noise_level"] = noise_name
            results.append(result)
    return results
