"""start_run may be sent again in the same process: it abandons the current run and starts a new one.

The property that matters is isolation: a run started after another run in the same process must
be indistinguishable from the same seed played in a fresh process. Every test below plays the
second run with a fixed policy and compares the full sequence of decisions against a fresh process.
"""

import pytest

from conftest import Game


def step(game, state):
    """Answer one decision with a fixed policy (first playable card, first option, ...)."""
    decision = state["decision"]
    if decision == "combat_play":
        return game.auto_combat(state)
    if decision == "map_select":
        choice = state["choices"][0]
        return game.act("select_map_node", col=choice["col"], row=choice["row"])
    if decision == "event_choice":
        options = [o for o in state["options"] if not o.get("is_locked")]
        if not options:
            return game.act("leave_room")
        return game.act("choose_option", option_index=options[0]["index"])
    if decision == "rest_site":
        options = [o for o in state["options"] if o.get("is_enabled", True)]
        if not options:
            return game.act("leave_room")
        return game.act("choose_option", option_index=options[0]["index"])
    if decision == "card_reward":
        return game.act("select_card_reward", card_index=0) if state["cards"] else game.act("skip_card_reward")
    if decision == "bundle_select":
        return game.act("select_bundle", bundle_index=0)
    if decision == "card_select":
        return game.act("select_cards", indices="0") if state["cards"] else game.act("skip_select")
    if decision == "shop":
        return game.act("leave_room")
    return game.act("proceed")


def play(game, state, max_steps=400):
    """Play from `state` until game over (or max_steps). Returns every decision seen, in order."""
    trace = [state]
    for _ in range(max_steps):
        assert state.get("type") != "error", state
        if state["decision"] == "game_over":
            break
        state = step(game, state)
        trace.append(state)
    return trace


def fresh_trace(seed, character="Ironclad", max_steps=400):
    """The reference: this seed played in a process that has never run anything else."""
    game = Game()
    try:
        return play(game, game.start(seed=seed, character=character), max_steps)
    finally:
        game.close()


def assert_same_run(actual, expected):
    assert len(actual) == len(expected)
    for number, (a, e) in enumerate(zip(actual, expected)):
        assert a == e, f"decision {number} differs after a restart"


def test_second_start_run_starts_a_new_run(game):
    first = game.start(seed="restart-a")
    assert first["decision"] == "event_choice"

    second = game.start(seed="restart-b")

    assert second.get("type") != "error", second
    assert second["decision"] == "event_choice"
    assert second["event_name"] == "Neow"
    assert second["context"]["floor"] == first["context"]["floor"]


@pytest.mark.parametrize("steps_before_restart", [0, 3, 25, 60])
def test_run_after_an_abandoned_run_matches_a_fresh_process(game, steps_before_restart):
    expected = fresh_trace("restart-second")

    # Abandon the first run wherever the fixed policy has taken it after this many decisions:
    # the Neow screen, the map, the middle of a combat, a reward screen...
    play(game, game.start(seed="restart-first"), max_steps=steps_before_restart)
    actual = play(game, game.start(seed="restart-second"))

    assert actual[-1]["decision"] == "game_over"
    assert_same_run(actual, expected)


def test_run_after_a_finished_run_matches_a_fresh_process(game):
    expected = fresh_trace("restart-second")

    finished = play(game, game.start(seed="restart-first"))
    assert finished[-1]["decision"] == "game_over"
    actual = play(game, game.start(seed="restart-second"))

    assert_same_run(actual, expected)


def test_same_seed_twice_in_one_process_plays_the_same_run(game):
    first = play(game, game.start(seed="restart-same"))
    second = play(game, game.start(seed="restart-same"))

    assert_same_run(second, first)


def test_restart_while_a_card_selection_is_pending(game):
    expected = fresh_trace("restart-second")

    state = game.start(seed="restart-first")
    game.skip_neow(state)
    game.enter_room("event", event="WOOD_CARVINGS")
    state = game.act("choose_option", option_index=0)
    assert state["decision"] == "card_select"  # the event is now waiting for select_cards

    actual = play(game, game.start(seed="restart-second"))

    assert_same_run(actual, expected)


def test_restart_with_a_different_character(game):
    expected = fresh_trace("restart-second", character="Ironclad")

    play(game, game.start(seed="restart-first", character="Defect"), max_steps=40)
    actual = play(game, game.start(seed="restart-second", character="Ironclad"))

    assert actual[0]["player"]["name"] == "The Ironclad"
    assert_same_run(actual, expected)


def test_many_runs_in_one_process(game):
    seeds = [f"restart-many-{i}" for i in range(6)]
    expected = {seed: fresh_trace(seed, max_steps=30) for seed in seeds}

    for seed in seeds:
        actual = play(game, game.start(seed=seed), max_steps=30)
        assert_same_run(actual, expected[seed])


# ─── Restarting while the abandoned run is waiting for the player ───


def test_restart_while_a_card_selection_is_pending_in_combat(game):
    expected = fresh_trace("restart-second")

    state = game.start(seed="restart-first")
    game.skip_neow(state)
    game.set_player(hp=80, max_hp=80, deck=["BURNING_PACT"] * 5 + ["STRIKE_IRONCLAD"] * 5)
    state = game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
    pact = next(c for c in state["hand"] if c["id"] == "CARD.BURNING_PACT")
    state = game.act("play_card", card_index=pact["index"])
    assert state["decision"] == "card_select"  # the card's action is paused mid-execution

    actual = play(game, game.start(seed="restart-second"))

    assert_same_run(actual, expected)


def test_restart_while_a_monster_is_waiting_for_the_player_to_choose_a_card(game):
    expected = fresh_trace("restart-second")

    state = game.start(seed="restart-first")
    game.skip_neow(state)
    game.enter_room("combat", encounter="KNOWLEDGE_DEMON_BOSS")  # its first move offers a choice of two curses
    state = game.act("end_turn")
    assert state["decision"] == "card_select"  # the enemy's turn is paused mid-move

    actual = play(game, game.start(seed="restart-second"))

    assert_same_run(actual, expected)


def test_restart_while_a_card_reward_is_pending(game):
    expected = fresh_trace("restart-second")

    state = game.start(seed="probe_5")  # this seed's Neow offers KALEIDOSCOPE
    option = next(o for o in state["options"] if o["text_key"].endswith(".KALEIDOSCOPE"))
    state = game.act("choose_option", option_index=option["index"])
    assert state["decision"] == "card_reward"  # the event is blocked until a card is picked

    actual = play(game, game.start(seed="restart-second"))

    assert_same_run(actual, expected)


def test_restart_while_a_bundle_selection_is_pending(game):
    expected = fresh_trace("restart-second")

    state = game.start(seed="probe_5")  # this seed's Neow offers SCROLL_BOXES
    option = next(o for o in state["options"] if o["text_key"].endswith(".SCROLL_BOXES"))
    state = game.act("choose_option", option_index=option["index"])
    assert state["decision"] == "bundle_select"

    actual = play(game, game.start(seed="restart-second"))

    assert_same_run(actual, expected)


def test_restart_from_a_shop_after_buying(game):
    expected = fresh_trace("restart-second")

    state = game.start(seed="restart-first")
    game.skip_neow(state)
    game.set_player(gold=999)
    state = game.enter_room("shop")
    assert state["decision"] == "shop"
    game.act("buy_card", card_index=0)

    actual = play(game, game.start(seed="restart-second"))

    assert actual[0]["player"]["gold"] == expected[0]["player"]["gold"]
    assert_same_run(actual, expected)


# ─── Saves ───


def test_load_save_replaces_the_current_run(game, tmp_path):
    save_path = tmp_path / "map_select.save"
    state = game.skip_neow(game.start(seed="restart-saved"))
    assert state["decision"] == "map_select"
    assert game.send({"cmd": "write_continue_save", "path": str(save_path)})["success"] is True
    saved_player = state["player"]

    play(game, game.start(seed="restart-first"), max_steps=25)  # a different run, left mid-way
    loaded = game.send({"cmd": "load_save", "path": str(save_path)})

    assert loaded["decision"] == "map_select"
    assert loaded["player"] == saved_player


def test_start_run_after_loading_a_save(game, tmp_path):
    expected = fresh_trace("restart-second")
    save_path = tmp_path / "map_select.save"
    game.skip_neow(game.start(seed="restart-saved"))
    assert game.send({"cmd": "write_continue_save", "path": str(save_path)})["success"] is True
    game.send({"cmd": "load_save", "path": str(save_path)})

    actual = play(game, game.start(seed="restart-second"))

    assert_same_run(actual, expected)


# ─── Many restarts at arbitrary points ───


def random_step(game, state, rng):
    """Like step(), but picks at random among the moves the fixed policy could make."""
    decision = state["decision"]
    if decision == "combat_play":
        playable = [c for c in state["hand"] if c.get("can_play")]
        if not playable or rng.random() < 0.15:
            return game.act("end_turn")
        card = rng.choice(playable)
        args = {"card_index": card["index"]}
        if card.get("target_type") == "AnyEnemy":
            args["target_index"] = rng.choice(state["enemies"])["index"]
        return game.act("play_card", **args)
    if decision == "map_select":
        choice = rng.choice(state["choices"])
        return game.act("select_map_node", col=choice["col"], row=choice["row"])
    if decision == "card_reward" and state["cards"] and rng.random() < 0.5:
        return game.act("select_card_reward", card_index=rng.randrange(len(state["cards"])))
    return step(game, state)


def test_restarts_at_random_points_never_change_the_next_run(game):
    import random
    rng = random.Random(0)
    expected = {i: fresh_trace(f"restart-next-{i}", max_steps=40) for i in range(3)}

    for round_number in range(12):
        # Play a throwaway run for a random number of random decisions, then abandon it.
        state = game.start(seed=f"restart-throwaway-{round_number}",
                           character=rng.choice(["Ironclad", "Silent", "Defect", "Regent", "Necrobinder"]))
        for _ in range(rng.randrange(0, 150)):
            if state.get("type") == "error" or state.get("decision") == "game_over":
                break
            state = random_step(game, state, rng)

        which = round_number % 3
        actual = play(game, game.start(seed=f"restart-next-{which}"), max_steps=40)
        assert_same_run(actual, expected[which])


# ─── Long-lived processes ───


@pytest.mark.slow
def test_finished_runs_do_not_pile_up_in_memory():
    """A process that plays run after run must not keep the old runs around.

    The .NET heap is capped at 40 MB here (a fresh host needs about 20 MB). A host that retains
    a third of a megabyte per run, as one did before the recorded save calls were dropped, fails
    with OutOfMemoryException around run 70.
    """
    game = Game(extra_env={"DOTNET_GCHeapHardLimit": "0x2800000"})
    try:
        for run in range(120):
            trace = play(game, game.start(seed=f"restart-memory-{run % 20}"))
            assert trace[-1]["decision"] == "game_over", f"run {run} did not finish"
    finally:
        game.close()
