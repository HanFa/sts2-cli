"""Whole co-op runs, played through the protocol by the seeded policy of seats_play."""

from conftest import Game
from seats_play import play

EVERY_DECISION = {"map_select", "combat_play", "card_reward", "card_select", "event_choice",
                  "rest_site", "shop", "treasure", "game_over"}


def run(characters, seed, **options):
    game = Game()
    try:
        return play(game, characters, seed, **options)
    finally:
        game.close()


def test_the_same_seed_and_the_same_actions_give_the_same_run():
    first = run(["Silent", "Regent"], "seats_same")
    second = run(["Silent", "Regent"], "seats_same")

    assert first["steps"] > 100
    assert second["trace"] == first["trace"]
    assert (second["act"], second["floor"]) == (first["act"], first["floor"])


def test_another_seed_gives_another_run():
    assert run(["Silent", "Regent"], "seats_same")["trace"] != run(["Silent", "Regent"], "seats_other")["trace"]


def test_a_party_plays_from_the_first_floor_to_victory_over_the_last_boss():
    # Sturdy: the policy plays badly, so the players get the hit points to live through three acts.
    result = run(["Ironclad", "Silent"], "seats_Ironclad_Silent_0", sturdy=True)

    assert result["victory"] is True
    assert result["act"] == 3
    assert EVERY_DECISION <= set(result["decisions"])
