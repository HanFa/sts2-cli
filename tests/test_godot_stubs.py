"""The game's models may only refer to Godot members that the stubs provide.

A method that refers to a missing one cannot be compiled. The first call to it throws
MissingMethodException, in the middle of a fight if the method belongs to a monster.
"""
from test_combat_timeout import engine_probe  # noqa: F401  (the fixture that builds and runs tests/EngineProbe)


def test_every_method_of_every_game_model_refers_only_to_members_that_exist(engine_probe):
    assert engine_probe("unreadable-model-methods")["unreadable"] == []


def test_every_command_refers_only_to_members_that_exist(engine_probe):
    # Among them the commands only a co-op run uses, such as handing a card to another player.
    assert engine_probe("unreadable-commands")["unreadable"] == []


def test_every_rest_site_option_refers_only_to_members_that_exist(engine_probe):
    # MEND, which only a co-op run offers, lays out the screen where the player picks whom to heal.
    assert engine_probe("unreadable-rest-site-options")["unreadable"] == []


def test_capitalize_turns_an_identifier_into_words_that_each_start_with_a_capital(engine_probe):
    assert engine_probe("capitalize") == {
        # The examples in Godot's documentation.
        "move_local_x": "Move Local X",
        "sceneFile_path": "Scene File Path",
        "2D, FPS, PNG": "2d, Fps, Png",
        # The game builds achievement names from ids like this one.
        "IRONCLAD": "Ironclad",
    }


def play_a_card_or_end_the_turn(game, state):
    """The first playable card, on the first enemy if it needs one. With nothing to play, end the turn."""
    for card in state["hand"]:
        if not card.get("can_play") or card.get("cost", 99) > state["energy"]:
            continue
        if card.get("target_type") != "AnyEnemy":
            return game.act("play_card", card_index=card["index"])
        if state["enemies"]:
            return game.act("play_card", card_index=card["index"], target_index=state["enemies"][0]["index"])
    return game.act("end_turn")


def test_test_subject_boss_can_be_fought_through_all_its_forms(game):
    # Its later forms recolour the monster whenever a power is applied to it.
    game.start(seed="boss")
    game.set_player(hp=9999, max_hp=9999, deck=["BREAK"] * 5 + ["GIANT_ROCK"] * 5)
    state = game.enter_room("combat", encounter="TEST_SUBJECT_BOSS")

    for _ in range(400):
        if state.get("decision") != "combat_play":
            break
        state = play_a_card_or_end_the_turn(game, state)

    assert state.get("type") != "error", state
    assert state["decision"] == "card_reward", state
