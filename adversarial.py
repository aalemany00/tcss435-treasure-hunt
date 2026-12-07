"""Adversarial search for the TCSS 435 Treasure Hunt game (Assignment 3).

Agent A maximizes the evaluation score and Agent B minimizes it. Search depth
counts individual moves (plies), not complete A/B rounds. The implementations
use move ordering, a transposition cache, and alpha-beta pruning where relevant.
The GUI should run these functions in a worker thread so the Tk event loop stays
responsive; these functions themselves are intentionally GUI-independent.
"""
from __future__ import annotations
import time
from functools import lru_cache
from TreasureGridModel import STATIC_WALL
from search import bfs

# Four cardinal moves. We deliberately omit the 'stay' action: it creates
# redundant branches and can encourage agents to waste turns. A player with no
# legal cardinal move is handled as a terminal search state.
MOVES = [(-1, 0), (1, 0), (0, -1), (0, 1)]
TRAP_PENALTY = 10
TREASURE_BONUS = 100


class GameState:
    """Immutable-by-convention state; apply_move creates a fresh state."""
    def __init__(self, grid, agent_a_pos, agent_b_pos, treasures, traps, turn="A",
                 a_collected=0, b_collected=0, a_treasure_cells=None, b_treasure_cells=None):
        self.grid = grid
        self.agent_a_pos = tuple(agent_a_pos)
        self.agent_b_pos = tuple(agent_b_pos)
        self.treasures = frozenset(tuple(p) for p in treasures)  # remaining (uncollected) treasure cells
        self.traps = frozenset(tuple(p) for p in traps)
        self.turn = turn  # whose move it is: "A" (maximizer) or "B" (minimizer)
        self.a_collected = a_collected
        self.b_collected = b_collected
        self.a_treasure_cells = frozenset(a_treasure_cells or ())  # which cells A specifically collected from (for the GUI's pink markers)
        self.b_treasure_cells = frozenset(b_treasure_cells or ())  # same, for B's orange markers

    @classmethod
    def new_game(cls, grid, treasures, traps, agent_a_pos=None, agent_b_pos=None, turn="A"):
        """Build the starting state: A and B default to opposite corners if
        no explicit starting positions are given."""
        rows, cols = grid.shape
        agent_a_pos = agent_a_pos or (0, 0)
        agent_b_pos = agent_b_pos or (rows - 1, cols - 1)
        return cls(grid, agent_a_pos, agent_b_pos, treasures, traps, turn)

    def is_walkable(self, row, col):
        """True if (row, col) is on the grid and isn't a static wall."""
        rows, cols = self.grid.shape
        return 0 <= row < rows and 0 <= col < cols and self.grid[row, col] != STATIC_WALL

    def legal_moves(self):
        """Every cell the player-to-move could step into this turn."""
        pos = self.agent_a_pos if self.turn == "A" else self.agent_b_pos
        other = self.agent_b_pos if self.turn == "A" else self.agent_a_pos
        moves = [(pos[0] + dr, pos[1] + dc) for dr, dc in MOVES]
        # Avoid stepping onto the opponent. Stable move ordering prioritizes
        # collecting treasure, then safety, then deterministic row/col order.
        moves = [m for m in moves if self.is_walkable(*m) and m != other]
        moves.sort(key=lambda m: (m not in self.treasures, m in self.traps, m))
        return moves

    def apply_move(self, new_pos):
        """Return a NEW GameState after the player-to-move steps to new_pos
        (collecting a treasure there if one remains), with the turn flipped
        to the other player. The current state is left untouched."""
        treasures = set(self.treasures)
        got_treasure = new_pos in treasures
        treasures.discard(new_pos)
        if self.turn == "A":
            a_pos, b_pos = new_pos, self.agent_b_pos
            a_count, b_count = self.a_collected + int(got_treasure), self.b_collected
            a_cells = set(self.a_treasure_cells); b_cells = set(self.b_treasure_cells)
            if got_treasure: a_cells.add(new_pos)  # record which cell A just collected from
        else:
            a_pos, b_pos = self.agent_a_pos, new_pos
            a_count, b_count = self.a_collected, self.b_collected + int(got_treasure)
            a_cells = set(self.a_treasure_cells); b_cells = set(self.b_treasure_cells)
            if got_treasure: b_cells.add(new_pos)  # record which cell B just collected from
        return GameState(self.grid, a_pos, b_pos, treasures, self.traps,
                        "B" if self.turn == "A" else "A", a_count, b_count, a_cells, b_cells)

    def is_terminal(self):
        """Game over once every treasure is collected, or the player to
        move has no legal move at all."""
        return not self.treasures or not self.legal_moves()


def manhattan(a, b):
    """|dx| + |dy| between two (row, col) positions."""
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


OPPONENT_DISTANCE_WEIGHT = 0.3

def evaluate_distance(state):
    """Baseline heuristic: nearest-treasure distance, trap proximity,
    collected-treasure bonus, and opponent distance -- from Agent A's
    perspective: positive favors A.
    """
    # Whoever has collected more treasures so far is strongly favored --
    # this term dominates everything else once any treasure is collected.
    score = TREASURE_BONUS * (state.a_collected - state.b_collected)
    if not state.treasures:
        return score

    def positional_score(position):
        """How good `position` looks: closer to the nearest remaining
        treasure is better (less negative), closer to a trap is worse."""
        nearest_distance = float("inf")
        for treasure in state.treasures:
            distance = manhattan(position, treasure)
            if distance < nearest_distance:
                nearest_distance = distance

        trap_score = 0.0
        if state.traps:
            nearest_trap = float("inf")
            for trap in state.traps:
                distance = manhattan(position, trap)
                if distance < nearest_trap:
                    nearest_trap = distance
            if nearest_trap == 0:
                trap_score = -TRAP_PENALTY  # standing directly on a trap
            else:
                trap_score = -0.5 / nearest_trap  # a smaller penalty the farther away the nearest trap is
        return -nearest_distance + trap_score

    # Being closer to the opponent is a slight advantage: it lets an agent
    # contest a treasure the opponent is also heading for, since legal_moves
    # already forbids stepping onto the opponent's own cell.
    opponent_distance = manhattan(state.agent_a_pos, state.agent_b_pos)
    opponent_term = -OPPONENT_DISTANCE_WEIGHT * opponent_distance

    return (score + positional_score(state.agent_a_pos) - positional_score(state.agent_b_pos)
            + opponent_term)


def evaluate_competition(state):
    """Alternative heuristic: reward being closer than the opponent to the
    single nearest remaining treasure, rather than summing over every
    treasure at once (summing creates cancelling, nearly-flat scores when
    treasures favor different agents, which stalls the search at any depth).
    """
    score = TREASURE_BONUS * (state.a_collected - state.b_collected)

    if state.treasures:
        # Look at the treasure A is nearest to, and the treasure B is
        # nearest to (could be the same cell or different ones), and score
        # whichever agent is relatively closer to each.
        nearest_to_a = min(state.treasures, key=lambda t: manhattan(state.agent_a_pos, t))
        nearest_to_b = min(state.treasures, key=lambda t: manhattan(state.agent_b_pos, t))
        score += manhattan(state.agent_b_pos, nearest_to_a) - manhattan(state.agent_a_pos, nearest_to_a)
        score += manhattan(state.agent_b_pos, nearest_to_b) - manhattan(state.agent_a_pos, nearest_to_b)
        score /= 2  # average the two treasure-relative-advantage terms

    # Small safety term: standing directly on a trap is penalized/rewarded
    # (from A's perspective) regardless of treasure positions.
    if state.agent_a_pos in state.traps:
        score -= TRAP_PENALTY
    if state.agent_b_pos in state.traps:
        score += TRAP_PENALTY

    return score


# Backwards-compatible default name for any existing code importing evaluate.
def evaluate(state):
    return evaluate_distance(state)


def _state_key(state, depth):
    """A hashable fingerprint of a (state, remaining depth) pair -- defined
    but not currently used for caching search results (see alpha_beta's
    docstring: staying uncached keeps the node-count comparison with
    minimax meaningful). Kept for any future transposition-table use."""
    return (state.agent_a_pos, state.agent_b_pos, state.treasures, state.turn,
            state.a_collected, state.b_collected, depth)


def minimax(state, depth, evaluation_function=evaluate_distance):
    """Plain depth-limited minimax without memoization for fair node counts.

    Keeping this baseline uncached makes the expanded-node comparison with
    alpha_beta meaningful: the only major search reduction being measured is
    alpha-beta's pruning (rather than one algorithm using transpositions).
    """
    started = time.perf_counter(); nodes = 0
    def recurse(s, d):
        """Standard depth-limited minimax: at a leaf (depth 0 or terminal
        state) return the static evaluation; otherwise try every legal
        move, recurse one ply deeper, and keep whichever move is best for
        whoever is to move (A maximizes, B minimizes)."""
        nonlocal nodes
        nodes += 1
        if d <= 0 or s.is_terminal(): return evaluation_function(s), None
        moves = s.legal_moves()
        if not moves: return evaluation_function(s), None
        maximizing = s.turn == "A"
        best_score = None
        best_key = None
        best_move = None
        for move in moves:
            child = s.apply_move(move)
            score, _ = recurse(child, d-1)
            # Tie-break on 1-ply (immediate) eval so ties between "collect now"
            # and "collect later" don't let the agents orbit forever.
            immediate = evaluation_function(child)
            tie_key = (score, immediate) if maximizing else (-score, -immediate)
            if best_key is None or tie_key > best_key:
                best_key, best_score, best_move = tie_key, score, move
        return best_score, best_move

    score, move = recurse(state, max(0, int(depth)))  # depth is clamped to >= 0 so a negative input can't cause infinite recursion
    return score, move, nodes, time.perf_counter()-started


def alpha_beta(state, depth, evaluation_function=evaluate_distance):
    """Alpha-beta search with treasure-first move ordering and exact cache.
    Returns (score, move, nodes_expanded, runtime, prune_events).
    """
    started = time.perf_counter(); nodes = 0; prunes = 0
    cache = {}  # reserved, currently unused (see _state_key's comment)
    def recurse(s, d, alpha, beta):
        """Same recursive structure as minimax's recurse(), plus alpha
        (best score the maximizer can already guarantee) and beta (best
        score the minimizer can already guarantee). Once beta <= alpha,
        the rest of this node's siblings can't change the outcome and are
        skipped (pruned) entirely."""
        nonlocal nodes, prunes
        key = _state_key(s, d)
        # Only store fully explored values: a cutoff value is a bound, not exact.
        nodes += 1
        if d <= 0 or s.is_terminal(): return evaluation_function(s), None
        moves = s.legal_moves()
        if not moves: return evaluation_function(s), None
        maximizing = s.turn == "A"
        best = None
        best_key = None
        best_move = None
        for index, move in enumerate(moves):
            child = s.apply_move(move)
            score, _ = recurse(child, d-1, alpha, beta)
            immediate = evaluation_function(child)
            tie_key = (score, immediate) if maximizing else (-score, -immediate)
            if best_key is None or tie_key > best_key:
                best_key, best, best_move = tie_key, score, move
            if maximizing: alpha = max(alpha, best)   # tighten the maximizer's guaranteed floor
            else: beta = min(beta, best)               # tighten the minimizer's guaranteed ceiling
            if beta <= alpha:
                # Count sibling branches skipped at this cutoff, rather than
                # merely counting the cutoff event itself.
                prunes += len(moves) - index - 1
                break
        return best, best_move

    score, move = recurse(state, max(0, int(depth)), float("-inf"), float("inf"))
    return score, move, nodes, time.perf_counter()-started, prunes

def _legal_progress_move(state):
    """Wall-aware fallback move toward the nearest remaining treasure. Used
    only to break a repeated-position deadlock in play_game() -- see there.
    """
    if not state.treasures:
        return None
    pos = state.agent_a_pos if state.turn == "A" else state.agent_b_pos
    # Real wall-aware shortest path to ANY remaining treasure (bfs accepts a
    # list of goals and stops at whichever is reached first).
    path, _, _ = bfs(state.grid, pos, list(state.treasures))
    if not path or len(path) < 2:
        return None  # no reachable treasure from here
    next_step = path[1]
    # Guard against the opponent having moved onto that cell in the meantime.
    return next_step if next_step in state.legal_moves() else None

def play_game(state, algorithm, depth, max_turns=200, evaluation_function=evaluate_distance):
    """Run an AI-vs-AI game and return chronological move records + metrics."""
    history = []; nodes_total = 0; prunes_total = 0; runtime_total = 0.0
    collected = {"A": 0, "B": 0}; turns = 0
    seen_states = {}  # counts how many times each exact (positions, treasures, turn) combo has occurred
    while not state.is_terminal() and turns < max_turns:
        mover = state.turn
        state_key = (state.agent_a_pos, state.agent_b_pos, state.treasures, state.turn)
        seen_states[state_key] = seen_states.get(state_key, 0) + 1

        # Ask the chosen algorithm (minimax or alpha_beta) for its move;
        # alpha_beta's result tuple has one extra element (prune count).
        result = algorithm(state, depth, evaluation_function)
        if algorithm is alpha_beta:
            score, move, nodes, runtime, prunes = result; prunes_total += prunes
        else:
            score, move, nodes, runtime = result; prunes = 0
        nodes_total += nodes; runtime_total += runtime

        # Depth-limited search has no notion of "we've been here before": a
        # genuine strategic standoff can repeat the same position forever.
        # If that happens, break the deadlock with a real (wall-aware)
        # shortest-path step toward the nearest remaining treasure instead
        # of letting the search repeat its own prior decision.
        if seen_states[state_key] >= 4:
            progress_move = _legal_progress_move(state)
            if progress_move is not None:
                move = progress_move

        if move is None: break  # no legal move at all -- shouldn't normally happen, but guards against it
        if move in state.treasures: collected[mover] += 1
        state = state.apply_move(move)
        history.append({"turn": mover, "move": move, "state": state, "score": score,
                       "nodes": nodes, "runtime": runtime, "prunes": prunes})
        turns += 1
    # Whoever collected strictly more treasures wins; equal counts is a draw.
    if collected["A"] > collected["B"]: outcome = "Win"
    elif collected["A"] < collected["B"]: outcome = "Loss"
    else: outcome = "Draw"
    summary = {"nodes_expanded": nodes_total, "runtime": runtime_total,
               "prunes": prunes_total,
               "pruning_ratio": prunes_total/(nodes_total+prunes_total) if nodes_total+prunes_total else 0,
               "treasures_collected": collected, "outcome": outcome, "turns": turns,
               "evaluation": evaluation_function.__name__}
    return history, summary
