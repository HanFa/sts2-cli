"""Monsters whose game code calls into Godot objects when they die: a death sound, the boss background.

Those objects do not exist headless, and the game calls some of them without a null check. The
call threw in the middle of the card that dealt the killing blow, so the card never reached the
discard pile and the fight did not end with its last enemy. Such a call must be skipped instead.
"""
import json
from pathlib import Path

import pytest

from conftest import Game
from test_godot_stubs import play_a_card_or_end_the_turn

TEXT_TABLES = Path(__file__).resolve().parents[1] / "localization_eng"
DECK = ["BREAK"] * 5 + ["GIANT_ROCK"] * 5  # neither card leaves the deck when played
STARTER_DECK = ["STRIKE_IRONCLAD"] * 5 + ["DEFEND_IRONCLAD"] * 5


def start_fight(game, encounter):
    game.start(seed="monster-presentation")
    game.set_player(hp=9999, max_hp=9999, deck=DECK)
    state = game.enter_room("combat", encounter=encounter)
    assert state["decision"] == "combat_play", state
    return state


def test_soul_nexus_dying_ends_the_fight_at_once(game):
    state = start_fight(game, "SOUL_NEXUS_ELITE")

    for _ in range(200):
        if state.get("decision") != "combat_play":
            break
        assert state["enemies"], "asked to play a card with no enemy left"
        state = play_a_card_or_end_the_turn(game, state)

    assert state["decision"] == "card_reward", state


def test_the_card_that_kills_an_arm_of_the_kaiser_crab_goes_to_the_discard_pile(game):
    state = start_fight(game, "KAISER_CRAB_BOSS")

    for _ in range(200):
        if state.get("decision") != "combat_play":
            break
        cards = len(state["hand"]) + state["draw_pile_count"] + state["discard_pile_count"]
        assert cards == len(DECK), state
        state = play_a_card_or_end_the_turn(game, state)

    assert state["decision"] == "card_reward", state


def encounter_ids():
    """Every encounter the game has text for. A few of them are text only (NEOW, GENERIC)."""
    text = json.loads((TEXT_TABLES / "encounters.json").read_text())
    return sorted({key.split(".")[0] for key in text})


def fight(game, encounter, deck, rounds):
    """Fight for up to `rounds` rounds with a player who cannot die. Returns the state the fight stopped at."""
    game.start(seed="monster-presentation")
    game.set_player(hp=99999, max_hp=99999, deck=deck)
    state = game.enter_room("combat", encounter=encounter)
    while state.get("decision") in ("combat_play", "card_select") and state.get("round", 0) <= rounds:
        if state["decision"] == "card_select":  # a monster's move makes the player choose a card
            state = game.act("select_cards", indices="0")
        else:
            state = play_a_card_or_end_the_turn(game, state)
    return state


@pytest.mark.slow
@pytest.mark.parametrize("deck, rounds, ways_to_end", [
    # Strong cards: every monster dies, splits, or changes form.
    (DECK, 150, {"card_reward"}),
    # Weak cards: every monster gets through its moves. One boss eats the player after a set number of turns.
    (STARTER_DECK, 30, {"card_reward", "combat_play", "game_over"}),
], ids=["quick kills", "long fights"])
def test_no_encounter_makes_the_game_throw(deck, rounds, ways_to_end, tmp_path):
    log = tmp_path / "host.log"
    with open(log, "w") as stderr:
        game = Game(stderr=stderr)
        try:
            ends = {encounter: fight(game, encounter, deck, rounds) for encounter in encounter_ids()}
        finally:
            game.close()

    fought = {encounter: state for encounter, state in ends.items() if "not found" not in state.get("message", "")}
    assert len(fought) == 90
    assert {encounter: state for encounter, state in fought.items() if state.get("decision") not in ways_to_end} == {}
    assert [line for line in log.read_text().splitlines() if "Exception" in line] == []
