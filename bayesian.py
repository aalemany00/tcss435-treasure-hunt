"""
bayesian.py -- Bayesian belief module for the Treasure Hunt project (Assignment 4).

Maintains an independent P(treasure at cell) belief for every non-wall cell on
the grid, updated from noisy single-cell scans using Bayes' rule. Standalone
and importable: it only depends on TreasureGridModel's cell-type constants,
not on the GUI or any search/adversarial code.

    belief = initialize_belief(grid)
    observation = simulate_observation(actual_grid, cell, fp_rate, fn_rate, rng)
    belief = update_belief(belief, cell, observation, fp_rate, fn_rate)
    best_cells = get_top_k_cells(belief, k=3, grid=grid)
    uncertainty = entropy(belief)
"""

import numpy as np
from TreasureGridModel import STATIC_WALL, TREASURE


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