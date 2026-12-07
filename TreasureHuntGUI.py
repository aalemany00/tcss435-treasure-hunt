"""
TreasureHuntGUI.py -- the Tkinter front end for the whole Treasure Hunt
project (Assignments 1-4). One grid canvas and one set of controls drives
every algorithm the project implements:
  - Uninformed search (BFS, DFS, UCS) and informed search (Greedy, A*) --
    animates a single agent finding a path to the nearest treasure.
  - Adversarial search (Minimax, Alpha-Beta) -- animates a two-agent AI vs.
    AI game, computed on a background thread so the GUI stays responsive.
  - Bayesian Exploration -- animates a single agent using noisy sensor scans
    and Bayesian belief updates to locate hidden treasures; the belief
    heatmap is drawn on the same grid canvas used by every other algorithm,
    and the entropy-over-time plot is embedded beside it (see the Bayesian
    Exploration section below for details).
"""
import tkinter as tk
import threading   # runs the adversarial Minimax/Alpha-Beta search off the main thread so Tk's event loop keeps responding
import queue       # hands the finished game result back to the main thread safely
import random
from matplotlib.figure import Figure                      # used only to build the embedded entropy plot (not shown as its own window)
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg  # embeds a matplotlib figure inside a Tk frame

from tkinter import messagebox
from pathlib import Path
from PIL import Image, ImageTk
from search import bfs_steps, dfs_steps, ucs_steps, greedy_best_first_steps, a_star_steps, compute_path_cost, \
    count_traps_triggered
from adversarial import (GameState, minimax, alpha_beta, play_game,
                         evaluate_distance, evaluate_competition)
from heuristics import manhattan_distance, euclidean_distance

from bayesian import (
    initialize_belief,
    update_belief,
    run_bayesian_episode,
    entropy
)

from TreasureGridModel import MyGridModel, EMPTY, START, STATIC_WALL, TREASURE, TRAP


class TreasureHuntGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Treasure Hunt Game")

        # Top bar with the hamburger menu button that opens Custom Grid Setup
        self.topbar = tk.Frame(self.root)
        self.topbar.pack(side=tk.TOP, fill="x", padx=10, pady=(10, 0))

        self.menu_button = tk.Button(
            self.topbar,
            text="☰",
            font=("Arial", 14),
            width=3,
            command=self.open_settings_menu
        )
        self.menu_button.pack(side=tk.LEFT)

        self.settings_window = None  # tracks the Custom Grid Setup popup, if open, so we don't ever open a second one

        self.model = MyGridModel(20)  # the grid data model: layout, treasures, traps, walls (Assignment 4 defaults to 20x20)
        self.start = self.model.start  # Agent A's starting cell
        self.agent_b_start = self._find_default_agent_b_start(self.start)  # Agent B's starting cell, for the two-agent adversarial game
        self.path = None          # the most recently found single-agent path (BFS/DFS/UCS/Greedy/A*), drawn as a yellow trail
        self.visited_cells = []   # every cell a single-agent search has expanded so far, for the animation
        self.animation_delay_ms = 10       # ms between animation ticks for BFS/DFS/UCS/Greedy/A*
        self.animation_steps_per_tick = 5  # how many generator steps to advance per tick, so the animation isn't painfully slow cell-by-cell
        # Noticeably slower/smaller-batched than the other algorithms so the
        # belief heatmap is actually watchable live during a demo, instead
        # of either taking 30-60s one-event-at-a-time or flashing by in ~1s.
        self.bayesian_animation_delay_ms = 80
        self.bayesian_animation_steps_per_tick = 2
        self._search_generator = None  # the active BFS/DFS/UCS/Greedy/A* step generator, advanced by the animation loop

        self.game_state = None   # the active adversarial (Minimax/Alpha-Beta) GameState, or None when no adversarial game is running
        self.game_trail = set()  # every cell either adversarial agent has visited, drawn in yellow
        # Bayesian animation state -- all rendered in the main window (the
        # grid canvas doubles as the belief heatmap, and the entropy plot is
        # embedded in entropy_frame) instead of opening separate pop-up windows.
        self.bayesian_step_index = 0
        self.bayesian_mode_active = False
        self.bayesian_current_position = None
        self.bayesian_live_belief = None
        self.entropy_canvas_widget = None

        image_path = Path(__file__).parent / "images" / "chess_guy.png"
        self.agent_original_image = Image.open(image_path)
        self.update_cell_size()

        # --- Bottom controls are built and packed FIRST, to the bottom, so
        # they always keep their space no matter how big the grid or how many
        # lines the stats label needs. The grid canvas (which has its own
        # scrollbars) gets whatever space is left over. ---

        self.button_frame = tk.Frame(self.root)

        # Sensor noise presets for Bayesian Exploration: (false_positive_rate,
        # false_negative_rate) per level, matching the assignment's examples.
        self.noise_options = {
            "Low": (0.05, 0.05),
            "Medium": (0.10, 0.20),
            "High": (0.20, 0.30)
        }

        self.noise_var = tk.StringVar(value="Medium")

        # The dropdown's full list of selectable algorithms -- dispatch() in
        # run_selected_algorithm() maps each of these to its own run_* method.
        self.algorithm_options = [
            "BFS", "DFS", "UCS", "Greedy",
            "A* (Manhattan)", "A* (Euclidean)",
            "Minimax", "Alpha-Beta",
            "Bayesian Exploration",
        ]
        self.algorithm_var = tk.StringVar(value=self.algorithm_options[0])
        self.algorithm_menu = tk.OptionMenu(self.button_frame, self.algorithm_var, *self.algorithm_options)
        self.algorithm_menu.config(width=16)
        self.algorithm_menu.pack(side=tk.LEFT, padx=5)

        # Sensor noise selection for Bayesian Exploration
        self.noise_label = tk.Label(
            self.button_frame,
            text="Sensor Noise:"
        )
        self.noise_label.pack(side=tk.LEFT, padx=(10, 2))

        self.noise_menu = tk.OptionMenu(
            self.button_frame,
            self.noise_var,
            *self.noise_options.keys()
        )
        self.noise_menu.config(width=8)
        self.noise_menu.pack(side=tk.LEFT, padx=2)

        # Random seed input for Bayesian experiments
        self.seed_label = tk.Label(
            self.button_frame,
            text="Seed:"
        )
        self.seed_label.pack(side=tk.LEFT, padx=(10, 2))

        self.seed_entry = tk.Entry(
            self.button_frame,
            width=6
        )
        self.seed_entry.insert(0, "42")
        self.seed_entry.pack(side=tk.LEFT, padx=2)

        # Targeting strategy for Bayesian Exploration: bonus "combine
        # inference with search" option, see bayesian.choose_target_with_astar.
        self.targeting_options = {
            "Manhattan": "manhattan",
            "A* (bonus)": "astar",
        }
        self.targeting_var = tk.StringVar(value="Manhattan")
        self.targeting_label = tk.Label(self.button_frame, text="Targeting:")
        self.targeting_label.pack(side=tk.LEFT, padx=(10, 2))
        self.targeting_menu = tk.OptionMenu(
            self.button_frame, self.targeting_var, *self.targeting_options.keys()
        )
        self.targeting_menu.config(width=12)
        self.targeting_menu.pack(side=tk.LEFT, padx=2)

        self.run_button = tk.Button(self.button_frame, text="Run", command=self.run_selected_algorithm)
        self.run_button.pack(side=tk.LEFT, padx=5)

        self.regenerate_button = tk.Button(self.root, text="Regenerate Grid", command=self.regenerate_grid)
        self.regenerate_button.pack(side=tk.BOTTOM, pady=(0, 15))

        self.stats_label = tk.Label(
            self.root,
            text="Select an algorithm to begin.",
            font=("Arial", 12),
            justify="left"
        )
        self.stats_label.pack(side=tk.BOTTOM, pady=10)

        self.button_frame.pack(side=tk.BOTTOM, pady=10)

        self.depth_label = tk.Label(self.button_frame, text="Depth:")
        self.depth_label.pack(side=tk.LEFT, padx=(15, 2))

        self.depth_entry = tk.Entry(self.button_frame, width=4)
        self.depth_entry.insert(0, "4")
        self.depth_entry.pack(side=tk.LEFT, padx=2)

        self.evaluation_label = tk.Label(self.button_frame, text="Evaluation:")
        self.evaluation_label.pack(side=tk.LEFT, padx=(10, 2))
        self.evaluation_options = {
            "Distance-based": evaluate_distance,
            "Treasure competition": evaluate_competition,
        }
        self.evaluation_var = tk.StringVar(value="Distance-based")
        self.evaluation_menu = tk.OptionMenu(
            self.button_frame, self.evaluation_var, *self.evaluation_options.keys()
        )
        self.evaluation_menu.config(width=19)
        self.evaluation_menu.pack(side=tk.LEFT, padx=2)


        # --- Grid canvas: packed LAST, so it fills whatever space is left ---

        self.grid_frame = tk.Frame(self.root)
        self.grid_frame.pack(side=tk.TOP, padx=10, pady=10)

        self.canvas = tk.Canvas(
            self.grid_frame,
            width=self.cell_size * self.model.size,
            height=self.cell_size * self.model.size,
            bg="white"
        )
        self.canvas.pack(side=tk.LEFT)

        # Entropy plot panel, shown beside the grid only during Bayesian
        # Exploration runs (populated in show_entropy_graph). A fixed size
        # plus pack_propagate(False) is required here: Tk's pack geometry
        # manager does not reliably pick up an embedded matplotlib canvas's
        # natural size, so without this the frame collapses to near-zero
        # width even though the canvas is packed inside it.
        self.entropy_frame = tk.Frame(self.grid_frame, width=420, height=400)
        self.entropy_frame.pack(side=tk.LEFT, padx=(10, 0))
        self.entropy_frame.pack_propagate(False)

        self._resize_window_to_content()
        self.draw_grid()

    def _resize_window_to_content(self):
        """Resize the window to fit its current contents (so the entropy
        panel isn't clipped once it appears), capped at the screen height.
        Computed explicitly from known widget sizes rather than
        winfo_reqwidth(), which doesn't reliably update immediately after
        embedding a matplotlib canvas.
        """
        self.root.update_idletasks()
        canvas_width = self.cell_size * self.model.size
        entropy_width = 460 if self.entropy_canvas_widget is not None else 0
        width = max(self.root.winfo_reqwidth(), canvas_width + entropy_width + 40)
        height = min(self.root.winfo_reqheight(), self.root.winfo_screenheight() - 80)
        self.root.geometry(f"{width}x{height}")

    def update_cell_size(self):
        """Recompute cell_size (pixels per grid cell) so the grid fits
        comfortably on screen regardless of grid size, then resize the
        canvas and the agent image to match. Must be called whenever
        model.size changes (e.g. after applying a custom grid)."""
        max_width = min(900, self.root.winfo_screenwidth() - 100)
        max_height = min(650, self.root.winfo_screenheight() - 300)  # leaves room below the grid for controls/stats
        size = max(1, self.model.size)
        self.cell_size = max(4, min(max_width // size, max_height // size))  # never smaller than 4px, even on a huge grid

        image = self.agent_original_image.resize(
            (self.cell_size, self.cell_size),
            Image.Resampling.LANCZOS
        )
        self.agent_image = ImageTk.PhotoImage(image)

        if hasattr(self, "canvas"):
            self.canvas.config(
                width=self.cell_size * self.model.size,
                height=self.cell_size * self.model.size
            )

    def open_settings_menu(self):
        """Open the Custom Grid Setup popup (the ☰ menu button), pre-filled
        with the current grid's size/positions so they're easy to tweak."""
        # If the settings window is already open, just bring it to front
        # instead of creating a second one
        if self.settings_window is not None and self.settings_window.winfo_exists():
            self.settings_window.lift()
            self.settings_window.focus_force()
            return

        self.settings_window = tk.Toplevel(self.root)
        self.settings_window.title("Custom Grid Setup")
        self.settings_window.resizable(False, False)
        # Keep it in front of the main window, but not block interacting with it
        self.settings_window.transient(self.root)

        def labeled_entry(row, label_text, default_value, width=20):
            tk.Label(self.settings_window, text=label_text).grid(
                row=row, column=0, sticky="w", padx=10, pady=5
            )
            entry = tk.Entry(self.settings_window, width=width)
            entry.insert(0, default_value)
            entry.grid(row=row, column=1, sticky="w", padx=10, pady=5)
            return entry

        self.size_entry = labeled_entry(0, "Grid Size (N):", str(self.model.size), width=6)
        self.start_entry = labeled_entry(1, "Agent A Start (row,col):", self._format_coord(self.model.start))
        self.agent_b_entry = labeled_entry(2, "Agent B Start (row,col):", self._format_coord(self.agent_b_start))
        self.treasure_entry = labeled_entry(3, "Treasures (row,col; row,col; ...):",
                                            self._format_coord_list(self._get_treasure_positions()))
        self.traps_entry = labeled_entry(4, "Traps (row,col; row,col; ...):",
                                         self._format_coord_list(self._get_trap_positions()))
        self.walls_entry = labeled_entry(5, "Walls (row,col; row,col; ...):",
                                         self._format_coord_list(sorted(self.model.wall_positions)))

        self.apply_button = tk.Button(
            self.settings_window,
            text="Apply Custom Grid",
            command=self.apply_custom_grid
        )
        self.apply_button.grid(row=6, column=0, columnspan=2, pady=(5, 10))

    def _parse_coord(self, text, label):
        """Parse a single "row,col" string into an (int, int) tuple, with a
        clear error message naming which field failed if it's malformed."""
        try:
            row_str, col_str = text.split(",")
            return (int(row_str.strip()), int(col_str.strip()))
        except (ValueError, AttributeError):
            raise ValueError(f"{label} must look like 'row,col', got: {text!r}")

    def _parse_coord_list(self, text, label):
        """Parse a "row,col; row,col; ..." string into a list of (int, int)
        tuples. An empty/blank string means an empty list (e.g. no traps)."""
        text = text.strip()
        if not text:
            return []
        return [self._parse_coord(part, label) for part in text.split(";") if part.strip()]

    def apply_custom_grid(self):
        """Read every Custom Grid Setup field, validate it, and rebuild the
        grid model from it -- this is what lets the demo scenarios use
        exact exam-specified coordinates instead of a random layout."""
        try:
            size = int(self.size_entry.get().strip())
            if size < 8:
                raise ValueError("Grid size (N) must be at least 8")

            start = self._parse_coord(self.start_entry.get(), "Agent A start")
            agent_b_start = self._parse_coord(self.agent_b_entry.get(), "Agent B start")
            treasures = self._parse_coord_list(self.treasure_entry.get(), "Treasure")
            traps = self._parse_coord_list(self.traps_entry.get(), "Trap")
            walls = self._parse_coord_list(self.walls_entry.get(), "Wall")

            if not (0 <= agent_b_start[0] < size and 0 <= agent_b_start[1] < size):
                raise ValueError("Agent B start must be inside the grid.")
            if agent_b_start == start or agent_b_start in treasures or agent_b_start in traps or agent_b_start in walls:
                raise ValueError("Agent B start must be a separate, empty cell (not Agent A, treasure, trap, or wall).")

            self.model.set_custom_grid(size, start, treasures, traps, walls)
        except ValueError as error:
            messagebox.showerror("Invalid Grid Setup", str(error))
            return

        self.start = self.model.start
        self.agent_b_start = agent_b_start
        self.path = None
        self.visited_cells = []
        self.game_state = None
        self.game_trail = set()
        self.bayesian_mode_active = False

        # Adjust cell size for the newly selected grid BEFORE resizing the
        # window -- resizing first would use the stale cell size from the
        # previous grid, leaving the window sized for the old grid and
        # letting markers near the edge of a larger new grid render outside
        # the visible window.
        self.update_cell_size()
        self.clear_entropy_panel()

        self.stats_label.config(text="Select an algorithm to begin.")
        self.draw_grid()

        if self.settings_window is not None and self.settings_window.winfo_exists():
            self.settings_window.destroy()

    def _find_default_agent_b_start(self, agent_a_start):
        """Choose a distant empty cell for Agent B on the current grid."""
        occupied = set(self._get_treasure_positions()) | set(self._get_trap_positions())
        occupied |= set(self.model.wall_positions)
        occupied.add(agent_a_start)
        best_position = None
        best_distance = -1
        for row in range(self.model.size):
            for col in range(self.model.size):
                position = (row, col)
                if position not in occupied:
                    distance = abs(row - agent_a_start[0]) + abs(col - agent_a_start[1])
                    if distance > best_distance:
                        best_distance = distance
                        best_position = position
        return best_position

    def regenerate_grid(self):
        # Generate a reproducible grid using the selected seed.
        try:
            seed = int(self.seed_entry.get().strip())
        except ValueError:
            messagebox.showerror(
                "Invalid Seed",
                "Please enter a whole number for the random seed."
            )
            return

        random.seed(seed)
        self.model.generate_grid()
        self.start = self.model.start
        self.agent_b_start = self._find_default_agent_b_start(self.start)
        # Clear the previous search path, visited-cell highlights, and any
        # adversarial or Bayesian run in progress -- agents shouldn't linger
        # on a new grid.
        self.path = None
        self.visited_cells = []
        self.game_state = None
        self.game_trail = set()
        self.bayesian_mode_active = False
        self.clear_entropy_panel()

        # Reset the statistics display
        self.stats_label.config(
            text="Select an algorithm to begin."
        )

        self.draw_grid()

    def draw_grid(self):
        """Redraw terrain, the yellow movement trace, collected-treasure colors,
        and the current positions of A and B. Agent-collected treasure markers
        persist after the treasure disappears from the game state.
        """
        self.canvas.delete("all")
        belief = self.bayesian_live_belief if self.bayesian_mode_active else None
        max_probability = float(belief.max()) if belief is not None and belief.size else 0.0

        for row in range(self.model.size):
            for col in range(self.model.size):
                cell = self.model.grid[row, col]
                pos = (row, col)
                x1, y1 = col * self.cell_size, row * self.cell_size
                x2, y2 = x1 + self.cell_size, y1 + self.cell_size
                color, symbol = "white", ""
                if cell == STATIC_WALL:
                    color, symbol = "gray", "#"
                elif cell == TRAP:
                    color, symbol = "lightcoral", "X"
                elif cell == TREASURE:
                    color, symbol = "lightgreen", "T"
                    if self.game_state is not None:
                        if pos in self.game_state.a_treasure_cells:
                            color, symbol = "pink", "A"
                        elif pos in self.game_state.b_treasure_cells:
                            color, symbol = "orange", "B"
                        elif pos not in self.game_state.treasures:
                            color, symbol = "lightgray", "✓"
                # Yellow is the shared path/trail color, except walls and the
                # retained pink/orange treasure-collection markers.
                if pos in getattr(self, "game_trail", set()) and cell == EMPTY:
                    color = "yellow"
                elif self.path and pos in self.path and pos != self.start and cell == EMPTY:
                    color = "yellow"
                # Bayesian Exploration: tint every non-wall cell by belief
                # (darker blue = higher probability of a treasure), on the
                # same canvas used for every other algorithm.
                if belief is not None and cell != STATIC_WALL:
                    probability = float(belief[row, col])
                    intensity = probability / max_probability if max_probability > 0 else 0.0
                    shade = int(255 * (1 - intensity))
                    color = f"#{shade:02x}{shade:02x}ff"
                self.canvas.create_rectangle(x1, y1, x2, y2, fill=color, outline="black")
                if symbol:
                    self.canvas.create_text((x1+x2)/2, (y1+y2)/2, text=symbol,
                        font=("Arial", max(9, self.cell_size//2), "bold"))
                if pos == self.start and self.game_state is None and not self.bayesian_mode_active:
                    self.canvas.create_image((x1+x2)/2, (y1+y2)/2, image=self.agent_image)
                if pos == self.agent_b_start and self.game_state is None and not self.bayesian_mode_active:
                    self.canvas.create_oval(x1+3, y1+3, x2-3, y2-3, fill="purple", outline="white")
                    self.canvas.create_text((x1+x2)/2, (y1+y2)/2, text="B", fill="white",
                        font=("Arial", max(9, self.cell_size//2), "bold"))
                if self.game_state is not None:
                    if pos == self.game_state.agent_a_pos:
                        self.canvas.create_oval(x1+3, y1+3, x2-3, y2-3, fill="blue", outline="white")
                        self.canvas.create_text((x1+x2)/2, (y1+y2)/2, text="A", fill="white",
                            font=("Arial", max(9, self.cell_size//2), "bold"))
                    if pos == self.game_state.agent_b_pos:
                        self.canvas.create_oval(x1+3, y1+3, x2-3, y2-3, fill="purple", outline="white")
                        self.canvas.create_text((x1+x2)/2, (y1+y2)/2, text="B", fill="white",
                            font=("Arial", max(9, self.cell_size//2), "bold"))

        if self.bayesian_mode_active and self.bayesian_current_position is not None:
            row, col = self.bayesian_current_position
            x1, y1 = col * self.cell_size, row * self.cell_size
            x2, y2 = x1 + self.cell_size, y1 + self.cell_size
            self.canvas.create_oval(x1+3, y1+3, x2-3, y2-3, fill="red", outline="black")

    def _set_controls_state(self, state):
        """Enable/disable every control widget together, e.g. tk.DISABLED
        while an animation is running so the user can't start a second one,
        then tk.NORMAL again once it finishes."""
        self.algorithm_menu.config(state=state)
        self.run_button.config(state=state)
        self.depth_entry.config(state=state)
        if hasattr(self, "evaluation_menu"):
            self.evaluation_menu.config(state=state)
        self.regenerate_button.config(state=state)
        self.menu_button.config(state=state)
        if hasattr(self, "minimax_button"): self.minimax_button.config(state=state)
        if hasattr(self, "alpha_beta_button"): self.alpha_beta_button.config(state=state)
        if hasattr(self, "noise_menu"): self.noise_menu.config(state=state)
        if hasattr(self, "seed_entry"): self.seed_entry.config(state=state)
        if hasattr(self, "targeting_menu"): self.targeting_menu.config(state=state)

    def run_selected_algorithm(self):
        """Called by the Run button: looks up which algorithm is selected in
        the dropdown and calls its corresponding run_* method."""
        choice = self.algorithm_var.get()
        if choice != "Bayesian Exploration":
            # Leaving Bayesian mode: drop the belief heatmap tinting and the
            # embedded entropy plot so the next algorithm's visuals are clean.
            self.bayesian_mode_active = False
            self.clear_entropy_panel()
        dispatch = {
            "BFS": lambda: self.run_search(bfs_steps, "BFS"),
            "DFS": lambda: self.run_search(dfs_steps, "DFS"),
            "UCS": lambda: self.run_search(ucs_steps, "UCS"),
            "Greedy": self.run_greedy_search,
            "A* (Manhattan)": lambda: self.run_astar_search(manhattan_distance, "Manhattan"),
            "A* (Euclidean)": lambda: self.run_astar_search(euclidean_distance, "Euclidean"),
            "Minimax": lambda: self.run_adversarial(minimax, "Minimax"),
            "Alpha-Beta": lambda: self.run_adversarial(alpha_beta, "Alpha-Beta"),
            "Bayesian Exploration": self.run_bayesian_search,
        }
        dispatch[choice]()

    def run_search(self, algorithm_steps, algorithm_name):
        """Drives BFS/DFS/UCS. `algorithm_steps` is one of the *_steps
        generator functions from search.py; _animate_search_step() pulls
        from it a few cells at a time until it's exhausted. (Greedy and A*
        below follow this exact same run/animate/finish pattern, just with
        their own heuristic bookkeeping added.)"""
        goal = self._get_treasure_positions()

        # Reset any previous search's visuals
        self.path = None
        self.visited_cells = []
        self.game_state = None

        # Lock out other actions while the animation is running
        self._set_controls_state(tk.DISABLED)
        self.stats_label.config(text=f"Running {algorithm_name}...")

        self._search_generator = algorithm_steps(self.model.grid, self.start, goal)
        self._animate_search_step(algorithm_name)

    def _animate_search_step(self, algorithm_name):
        """One animation tick: pull animation_steps_per_tick cells from the
        search generator, record each as visited, then redraw. When the
        generator is exhausted (StopIteration), its return value carries the
        final (path, nodes_expanded, runtime) tuple."""
        finished_result = None

        for _ in range(self.animation_steps_per_tick):
            try:
                current = next(self._search_generator)
            except StopIteration as finished:
                finished_result = finished.value
                break

            if current != self.start and current not in self._get_treasure_positions():
                self.visited_cells.append(current)

        self.draw_grid()

        if finished_result is not None:
            path, nodes_expanded, runtime = finished_result
            self._finish_search(algorithm_name, path, nodes_expanded, runtime)
            return

        # Not done yet -- schedule the next tick.
        self.root.after(
            self.animation_delay_ms,
            lambda: self._animate_search_step(algorithm_name)
        )

    def _finish_search(self, algorithm_name, path, nodes_expanded, runtime):
        """Called once the search generator is exhausted: draw the final
        path and report its stats."""
        # Store the path so the GUI can highlight it
        self.path = path
        self.draw_grid()

        # statistics displayed on GUI
        if path:
            path_cost = compute_path_cost(self.model.grid, path)
            traps_triggered = count_traps_triggered(self.model.grid, path)
        else:
            path_cost = "No path found"
            traps_triggered = 0

        # Print results
        print("Path:", path)
        print("Path cost:", path_cost)
        print("Nodes expanded:", nodes_expanded)
        print("Runtime:", runtime)

        self.stats_label.config(
            text=f"{algorithm_name} finished\n"
                 f"Path cost: {path_cost}\n"
                 f"Nodes Expanded: {nodes_expanded}\n"
                 f"Execution Time: {runtime:.6f} seconds\n"
                 f"Traps Triggered: {traps_triggered}"
        )

        self._set_controls_state(tk.NORMAL)

    def _get_treasure_positions(self):
        """All treasure cells as a list of (row, col) tuples. Supports both
        today's single-treasure model and an updated multi-treasure model
        (treasure_positions list), once the grid setup gets updated for
        2-3 treasures."""
        if hasattr(self.model, "treasure_positions") and self.model.treasure_positions:
            return list(self.model.treasure_positions)
        return [self.model.treasure_position]

    def _format_coord(self, coord):
        """(row, col) tuple -> "row,col" string, for the Custom Grid Setup entry fields."""
        return f"{coord[0]},{coord[1]}"

    def _format_coord_list(self, coords):
        """List of (row, col) tuples -> "row,col; row,col; ..." string."""
        return "; ".join(self._format_coord(c) for c in coords)

    def _get_trap_positions(self):
        """All trap cells as a list of (row, col) tuples. Supports both
        today's single-trap model and a model updated to track multiple
        traps (trap_positions list)."""
        if hasattr(self.model, "trap_positions") and self.model.trap_positions:
            return list(self.model.trap_positions)
        if self.model.trap_position is not None:
            return [self.model.trap_position]
        return []

    def run_greedy_search(self):
        goal = self._get_treasure_positions()

        self.path = None
        self.visited_cells = []
        self.game_state = None
        self._heuristic_log = {}

        self._set_controls_state(tk.DISABLED)
        self.stats_label.config(text="Running Greedy Best-First Search...")

        self._search_generator = greedy_best_first_steps(
            self.model.grid, self.start, goal,
            heuristic=manhattan_distance,
            heuristic_log=self._heuristic_log
        )
        self._animate_greedy_step()

    def _animate_greedy_step(self):
        finished_result = None

        for _ in range(self.animation_steps_per_tick):
            try:
                current = next(self._search_generator)
            except StopIteration as finished:
                finished_result = finished.value
                break

            if current != self.start and current not in self._get_treasure_positions():
                self.visited_cells.append(current)

        self.draw_grid()

        if finished_result is not None:
            path, nodes_expanded, runtime = finished_result
            self._finish_greedy_search(path, nodes_expanded, runtime)
            return

        self.root.after(self.animation_delay_ms, self._animate_greedy_step)

    def _finish_greedy_search(self, path, nodes_expanded, runtime):
        self.path = path
        self.draw_grid()

        if path:
            path_cost = compute_path_cost(self.model.grid, path)
            traps_triggered = count_traps_triggered(self.model.grid, path)
        else:
            path_cost = "No path found"
            traps_triggered = 0

        reached_treasure = path[-1] if path else None
        start_heuristic = self._heuristic_log.get(self.start)

        print("Path:", path)
        print("Path cost:", path_cost)
        print("Nodes expanded:", nodes_expanded)
        print("Runtime:", runtime)
        print("Heuristic values computed:", self._heuristic_log)

        self.stats_label.config(
            text=f"Greedy Best-First Search finished\n"
                 f"Goal treasure: {reached_treasure}\n"
                 f"Path cost: {path_cost}\n"
                 f"Nodes Expanded: {nodes_expanded}\n"
                 f"Execution Time: {runtime:.6f} seconds\n"
                 f"Traps Triggered: {traps_triggered}\n"
                 f"Start heuristic (Manhattan to goal): {start_heuristic}\n"
                 f"Heuristic values computed: {len(self._heuristic_log)}"
        )

        self._set_controls_state(tk.NORMAL)

    def run_astar_search(self, heuristic, heuristic_name):
        goal = self._get_treasure_positions()

        self.path = None
        self.visited_cells = []
        self.game_state = None
        self._heuristic_log = {}
        self._astar_heuristic_name = heuristic_name

        self._set_controls_state(tk.DISABLED)
        self.stats_label.config(text=f"Running A* Search ({heuristic_name})...")

        self._search_generator = a_star_steps(
            self.model.grid, self.start, goal,
            heuristic=heuristic,
            heuristic_log=self._heuristic_log
        )
        self._animate_astar_step()

    def _animate_astar_step(self):
        finished_result = None

        for _ in range(self.animation_steps_per_tick):
            try:
                current = next(self._search_generator)
            except StopIteration as finished:
                finished_result = finished.value
                break

            if current != self.start and current not in self._get_treasure_positions():
                self.visited_cells.append(current)

        self.draw_grid()

        if finished_result is not None:
            path, nodes_expanded, runtime = finished_result
            self._finish_astar_search(path, nodes_expanded, runtime)
            return

        self.root.after(self.animation_delay_ms, self._animate_astar_step)

    def _finish_astar_search(self, path, nodes_expanded, runtime):
        self.path = path
        self.draw_grid()

        if path:
            path_cost = compute_path_cost(self.model.grid, path)
            traps_triggered = count_traps_triggered(self.model.grid, path)
        else:
            path_cost = "No path found"
            traps_triggered = 0

        reached_treasure = path[-1] if path else None
        start_heuristic = self._heuristic_log.get(self.start)

        print("Path:", path)
        print("Path cost:", path_cost)
        print("Nodes expanded:", nodes_expanded)
        print("Runtime:", runtime)
        print("Heuristic values computed:", self._heuristic_log)

        self.stats_label.config(
            text=f"A* Search ({self._astar_heuristic_name}) finished\n"
                 f"Goal treasure: {reached_treasure}\n"
                 f"Path cost: {path_cost}\n"
                 f"Nodes Expanded: {nodes_expanded}\n"
                 f"Execution Time: {runtime:.6f} seconds\n"
                 f"Traps Triggered: {traps_triggered}\n"
                 f"Start heuristic ({self._astar_heuristic_name} to goal): {start_heuristic}\n"
                 f"Heuristic values computed: {len(self._heuristic_log)}"
        )

        self._set_controls_state(tk.NORMAL)

    def run_adversarial(self, algorithm, algorithm_name):
        """Run an AI-vs-AI game off the Tk main thread, then animate its history.
        The worker thread performs search only; Tk widgets are updated exclusively
        from the main thread via a queue poll.
        """
        try:
            depth = int(self.depth_entry.get().strip())
            if depth < 1 or depth > 8:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid Depth", "Depth must be an integer from 1 through 8. Depth 7-8 can still take a long time.")
            return
        if depth >= 7 and not messagebox.askyesno("High Search Depth",
            "Depth 7 or 8 may take substantial time despite optimizations. Continue?"):
            return
        # Set up the starting two-agent game state and show it immediately,
        # before the (potentially slow, for high depths) search even starts.
        self.game_state = GameState.new_game(self.model.grid, self._get_treasure_positions(),
            self._get_trap_positions(), agent_a_pos=self.start, agent_b_pos=self.agent_b_start)
        self.game_trail = {self.game_state.agent_a_pos, self.game_state.agent_b_pos}
        self.path = None; self.visited_cells = []
        self._set_controls_state(tk.DISABLED)
        self.stats_label.config(text=f"Calculating {algorithm_name} game at depth {depth}...\nThe GUI remains responsive while search runs.")
        self.draw_grid()
        self._game_algorithm_name, self._game_depth = algorithm_name, depth
        evaluation_name = self.evaluation_var.get()
        evaluation_function = self.evaluation_options[evaluation_name]
        self._game_evaluation_name = evaluation_name

        # play_game() computes the ENTIRE game (every Minimax/Alpha-Beta
        # search call for every turn) up front -- at higher depths this can
        # take real time, so it runs on a background thread instead of
        # blocking Tk's event loop. The thread only ever puts its result on
        # this queue; it never touches any Tk widget directly (Tkinter is
        # not thread-safe), so all GUI updates happen back on the main
        # thread via _poll_adversarial_worker().
        self._worker_queue = queue.Queue()
        def worker():
            try:
                result = play_game(self.game_state, algorithm, depth,
                                   evaluation_function=evaluation_function)
                self._worker_queue.put(("ok", result))
            except Exception as exc:
                self._worker_queue.put(("error", exc))
        threading.Thread(target=worker, daemon=True).start()
        self.root.after(100, self._poll_adversarial_worker)

    def _poll_adversarial_worker(self):
        """Poll the background worker without blocking Tk's event loop."""
        try:
            status, payload = self._worker_queue.get_nowait()
        except queue.Empty:
            # Not ready yet -- check again shortly instead of blocking.
            self.root.after(100, self._poll_adversarial_worker)
            return
        if status == "error":
            messagebox.showerror("Search Error", str(payload))
            self._set_controls_state(tk.NORMAL)
            return
        # The whole game's move-by-move history is ready; animate it turn by
        # turn (the search itself already finished on the worker thread).
        self._game_history, self._game_summary = payload
        self._game_step_index = 0
        self._animate_game_step()

    def _animate_game_step(self):
        """Replay one pre-computed turn of the adversarial game per tick."""
        if self._game_step_index >= len(self._game_history):
            self._finish_adversarial_game()
            return
        record = self._game_history[self._game_step_index]
        self.game_state = record["state"]
        self.game_trail.add(self.game_state.agent_a_pos)
        self.game_trail.add(self.game_state.agent_b_pos)
        self._game_step_index += 1
        self.draw_grid()
        self.root.after(max(60, self.animation_delay_ms * 4), self._animate_game_step)

    def _finish_adversarial_game(self):
        """Report the final Minimax/Alpha-Beta game outcome and stats."""
        summary = self._game_summary
        prune_line = (f"Prune events: {summary['prunes']}  Observed pruning ratio: {summary['pruning_ratio']:.2%}\n"
                      if self._game_algorithm_name == "Alpha-Beta" else "")
        self.stats_label.config(text=f"{self._game_algorithm_name} (depth {self._game_depth}) finished\n"
            f"Evaluation: {self._game_evaluation_name}\n"
            f"Turns played: {summary['turns']}\nNodes expanded: {summary['nodes_expanded']}\n"
            f"Execution Time: {summary['runtime']:.6f} seconds\n{prune_line}"
            f"Treasures -- A: {summary['treasures_collected']['A']}  B: {summary['treasures_collected']['B']}\n"
            f"Outcome (Agent A): {summary['outcome']}\nYellow: movement trail | Pink: A's treasure | Orange: B's treasure")
        self._set_controls_state(tk.NORMAL)

    def run_bayesian_search(self):
        """Run Bayesian exploration, then animate it in the main window --
        the grid canvas doubles as the belief heatmap (see draw_grid) and the
        entropy plot is embedded in entropy_frame, instead of opening any
        separate pop-up windows.
        """
        # Clear any leftover state from a prior adversarial game or search --
        # otherwise a stale game_state keeps drawing its own agent markers
        # (e.g. a leftover blue Agent A circle) on top of the Bayesian
        # belief heatmap.
        self.game_state = None
        self.game_trail = set()
        self.path = None
        self.visited_cells = []

        grid = self.model.grid_copy()
        self.bayesian_initial_belief = initialize_belief(grid)

        # Get the selected sensor noise settings.
        noise_level = self.noise_var.get()
        false_positive, false_negative = self.noise_options[noise_level]

        # Read and validate the random seed.
        try:
            seed = int(self.seed_entry.get().strip())
        except ValueError:
            messagebox.showerror(
                "Invalid Seed",
                "Please enter a whole number for the random seed."
            )
            return

        # Disable controls while Bayesian Exploration runs.
        self._set_controls_state(tk.DISABLED)

        target_strategy = self.targeting_options[self.targeting_var.get()]

        history, metrics, final_belief = run_bayesian_episode(
            grid,
            self.start,
            false_positive_rate=false_positive,
            false_negative_rate=false_negative,
            seed=seed,
            target_strategy=target_strategy
        )

        self.bayesian_history = history
        self.bayesian_metrics = metrics
        self.bayesian_belief = final_belief

        # Prepare the Bayesian animation.
        self.bayesian_mode_active = True
        self.bayesian_step_index = 0
        self.bayesian_graph_shown = False
        self.bayesian_current_position = self.start
        self.bayesian_scanned_cells = set()
        self.bayesian_moves_completed = 0

        # Start with the original belief probabilities.
        self.bayesian_live_belief = self.bayesian_initial_belief.copy()

        # Keep track of entropy as scans are replayed.
        self.bayesian_entropy_history = [
            entropy(self.bayesian_live_belief)
        ]

        self.stats_label.config(
            text=(
                "Bayesian Exploration Running\n"
                f"Targeting: {self.targeting_var.get()}\n"
                "Scans completed: 0\nMoves completed: 0"
            )
        )

        self.clear_entropy_panel()
        self.draw_grid()

        # Begin replaying the scans and movements
        self.root.after(100, self.animate_bayesian_step)

    def clear_entropy_panel(self):
        """Remove any embedded entropy plot from entropy_frame."""
        for widget in self.entropy_frame.winfo_children():
            widget.destroy()
        self.entropy_canvas_widget = None
        self._resize_window_to_content()

    def animate_bayesian_step(self):
        """Replay a batch of Bayesian scans/movements per tick (same
        animation_steps_per_tick batching every other algorithm in this GUI
        uses) instead of one event per 100ms tick -- the latter made a
        ~300-500 event run take 30-60 seconds to watch, far too slow for a
        live demo.
        """
        metrics = self.bayesian_metrics
        current_entropy = None

        for _ in range(self.bayesian_animation_steps_per_tick):
            if self.bayesian_step_index >= len(self.bayesian_history):
                break

            event = self.bayesian_history[self.bayesian_step_index]
            event_type = event["type"]
            position = event["position"]

            if event_type == "scan":
                # Update probabilities using the recorded sensor reading.
                self.bayesian_live_belief = update_belief(
                    self.bayesian_live_belief,
                    position,
                    event["observation"],
                    metrics["false_positive_rate"],
                    metrics["false_negative_rate"]
                )
                self.bayesian_scanned_cells.add(position)
                current_entropy = entropy(self.bayesian_live_belief)
                self.bayesian_entropy_history.append(current_entropy)

            elif event_type == "move":
                self.bayesian_current_position = position
                self.bayesian_moves_completed += 1

            elif event_type == "collect":
                self.bayesian_live_belief[position] = 0.0

            self.bayesian_step_index += 1

        # Refresh the belief heatmap and agent marker once per tick, not
        # once per event.
        self.draw_grid()

        # Continue animating if there are more events.
        if self.bayesian_step_index < len(self.bayesian_history):
            scans_completed = len(self.bayesian_entropy_history) - 1
            if current_entropy is None:
                current_entropy = entropy(self.bayesian_live_belief)

            self.stats_label.config(
                text=(
                    "Bayesian Exploration Running\n"
                    f"Scans completed: {scans_completed}\n"
                    f"Moves completed: {self.bayesian_moves_completed}\n"
                    f"Current Entropy: {current_entropy:.4f}\n"
                    f"Remaining events: "
                    f"{len(self.bayesian_history) - self.bayesian_step_index}"
                )
            )

            self.root.after(self.bayesian_animation_delay_ms, self.animate_bayesian_step)

        else:
            # All events have been processed.
            self.stats_label.config(
                text=(
                    "Bayesian Exploration Finished\n"
                    f"Targeting: {metrics.get('target_strategy', 'manhattan')}\n"
                    f"Treasures found: {metrics['treasures_found']}/"
                    f"{metrics['treasures_total']}\n"
                    f"Scans: {metrics['scans']}\n"
                    f"Moves: {metrics['moves']}\n"
                    f"Accuracy: {metrics['localization_accuracy']:.2%}\n"
                    f"Final Entropy: {metrics['entropy']:.4f}\n"
                    # Algorithm-only runtime (the search/decision loop itself,
                    # timed inside run_bayesian_episode) -- this excludes the
                    # GUI animation entirely, since the animation replays an
                    # already-computed history after the algorithm returned.
                    f"Execution Time: {metrics['runtime']:.6f} seconds\n"
                    f"Leaderboard Score: {metrics['cumulative_score']:.2f}"
                )
            )

            # Enable the controls again after the animation.
            self._set_controls_state(tk.NORMAL)

            # Open only one graph for this completed animation.
            if not getattr(self, "bayesian_graph_shown", False):
                self.bayesian_graph_shown = True
                self.show_entropy_graph()


    def show_entropy_graph(self):
        """Embed a plot of entropy over scans in entropy_frame, beside the
        grid in the main window, instead of opening a separate window."""
        self.clear_entropy_panel()

        entropy_values = self.bayesian_entropy_history
        scan_numbers = list(range(len(entropy_values)))

        figure = Figure(figsize=(4, 3.5), dpi=100)
        axes = figure.add_subplot(111)
        axes.plot(
            scan_numbers, entropy_values,
            marker=".", markersize=3, linewidth=1.5, label="Belief Entropy"
        )
        axes.set_xlabel("Number of Scans")
        axes.set_ylabel("Entropy (bits)")
        axes.set_title("Entropy Over Time")
        axes.grid(True, alpha=0.3)
        axes.legend()
        figure.tight_layout()

        canvas = FigureCanvasTkAgg(figure, master=self.entropy_frame)
        canvas.draw()
        canvas.get_tk_widget().pack()
        self.entropy_canvas_widget = canvas
        self._resize_window_to_content()
if __name__ == "__main__":
    root = tk.Tk()
    app = TreasureHuntGUI(root)
    root.mainloop()