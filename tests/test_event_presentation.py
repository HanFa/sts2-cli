"""Event options whose game code calls into Godot objects: sound, screen shake, portraits.

Those objects do not exist headless, and the game calls some of them without a null check.
Such a call must be skipped, and everything else the option does (healing, gold, the next
page of options) must still happen.
"""
import json
from pathlib import Path

import pytest

from test_combat_timeout import engine_probe  # noqa: F401  (the fixture that builds and runs tests/EngineProbe)

TEXT_TABLES = Path(__file__).resolve().parents[1] / "localization_eng"
# Its options open a minigame screen, and the host has no decision for that minigame.
NOT_PLAYABLE_HEADLESS = {"CRYSTAL_SPHERE"}


def test_a_call_on_a_godot_object_is_made_when_the_object_exists_and_skipped_when_it_does_not(engine_probe):
    # The stand-in game code:
    #   lamp.Set(bright ? 10 : 5); left = lamp.Dim(2, "x")
    #   return f"{left}, {lamp.Describe()}, {lamp.Where()}"      Where() is Spot(Brightness, 2, 3)
    result = engine_probe("godot-calls")

    assert result["bright"] == "7, lamp at 7, Spot { X = 7, Y = 2, Z = 3 }"  # 10 - (2 + len("x"))
    assert result["dim"] == "2, lamp at 2, Spot { X = 2, Y = 2, Z = 3 }"  # 5 - (2 + len("x"))
    # Nothing ran: the number defaults to 0, the text to nothing, the struct to all zeros.
    assert result["missing"] == "0, , Spot { X = 0, Y = 0, Z = 0 }"


def enter_event(game, event, **player):
    game.start(seed="event-presentation")
    game.set_player(**player)
    state = game.enter_room("event", event=event)
    assert state["decision"] == "event_choice", state
    return state


def option(state, name):
    """The option whose text key ends in `name`, e.g. "REST"."""
    return next(o for o in state["options"] if o["text_key"].endswith("." + name))


def choose(game, state, name):
    return game.act("choose_option", option_index=option(state, name)["index"])


def option_names(state):
    return [o["text_key"].split(".")[-1] for o in state["options"]]


def count(state, card_id):
    return [c["id"] for c in state["player"]["deck"]].count(card_id)


def test_dense_vegetation_rest_heals_and_then_offers_the_fight(game):
    state = enter_event(game, "DENSE_VEGETATION", hp=40, max_hp=80)
    heal = option(state, "REST")["vars"]["Heal"]

    state = choose(game, state, "REST")

    assert state["decision"] == "event_choice", state
    assert state["player"]["hp"] == 40 + heal
    assert [o["text_key"] for o in state["options"]] == ["DENSE_VEGETATION.pages.REST.options.FIGHT"]

    state = choose(game, state, "FIGHT")

    assert state["decision"] == "combat_play", state


def test_jungle_maze_join_forces_pays_the_gold_and_ends_the_event(game):
    state = enter_event(game, "JUNGLE_MAZE_ADVENTURE", hp=40, max_hp=80, gold=100)
    gold = option(state, "JOIN_FORCES")["vars"]["JoinForcesGold"]

    state = choose(game, state, "JOIN_FORCES")

    assert state["decision"] == "map_select", state
    assert state["player"]["gold"] == 100 + gold
    assert state["player"]["hp"] == 40


def test_amalgamator_combines_two_strikes_into_one_new_card(game):
    state = enter_event(game, "AMALGAMATOR")
    strikes, deck_size = count(state, "CARD.STRIKE_IRONCLAD"), len(state["player"]["deck"])

    state = choose(game, state, "COMBINE_STRIKES")
    assert state["decision"] == "card_select", state
    state = game.act("select_cards", indices="0,1")

    assert state["decision"] == "map_select", state
    assert count(state, "CARD.STRIKE_IRONCLAD") == strikes - 2
    assert len(state["player"]["deck"]) == deck_size - 2 + 1


def test_punch_off_nab_adds_the_curse_and_gives_a_relic(game):
    state = enter_event(game, "PUNCH_OFF")
    relics = len(state["player"]["relics"])

    state = choose(game, state, "NAB")

    assert state["decision"] == "map_select", state
    assert count(state, "CARD.INJURY") == 1
    assert len(state["player"]["relics"]) == relics + 1


def test_trial_accept_shows_the_case_to_decide(game):
    state = enter_event(game, "TRIAL")

    state = choose(game, state, "ACCEPT")

    assert state["decision"] == "event_choice", state
    assert option_names(state) == ["GUILTY", "INNOCENT"]


def test_waterfall_enter_shows_what_is_behind_it(game):
    state = enter_event(game, "WATERFALL_OF_OBVIOUS_SECRETS", gold=100)

    state = choose(game, state, "ENTER")

    assert state["decision"] == "event_choice", state
    assert option_names(state) == ["BE_NICE", "BEAT_UP", "NEGOTIATE"]


def event_ids():
    """Every event the game's text tables name. A few of the names there are not events."""
    names = set()
    for table in ("events.json", "ancients.json"):
        names.update(key.split(".")[0] for key in json.loads((TEXT_TABLES / table).read_text()))
    return sorted(names - NOT_PLAYABLE_HEADLESS)


def enter_for_sweep(game, event):
    game.start(seed="event-sweep")
    game.set_player(hp=40, max_hp=80, gold=500)
    return game.enter_room("event", event=event)


def answer_until_the_event_is_over(game, state):
    """Give the first legal answer to every prompt the event still raises."""
    for _ in range(15):
        decision = state.get("decision")
        if decision == "event_choice":
            unlocked = [o for o in state["options"] if not o.get("is_locked")]
            if not unlocked:
                return state
            state = game.act("choose_option", option_index=unlocked[0]["index"])
        elif decision == "card_select":
            wanted = min(max(1, state.get("min_select", 1)), len(state["cards"]))
            state = game.act("select_cards", indices=",".join(str(i) for i in range(wanted)))
        elif decision == "card_reward":
            state = game.act("select_card_reward", card_index=0)
        elif decision == "bundle_select":
            state = game.act("select_bundle", bundle_index=0)
        else:
            return state
    return state


@pytest.mark.slow
def test_every_option_of_every_event_can_be_chosen_without_an_error(game):
    errors = []
    for event in event_ids():
        state = enter_for_sweep(game, event)
        if "not found" in state.get("message", ""):
            continue  # a name in the text tables that is not an event
        for position in range(len(state.get("options", []))):
            option = enter_for_sweep(game, event)["options"][position]
            if option.get("is_locked"):
                continue
            state = game.act("choose_option", option_index=option["index"])
            state = answer_until_the_event_is_over(game, state)
            if state.get("type") == "error":
                errors.append(f"{option['text_key']}: {state['message']}")

    assert errors == []
