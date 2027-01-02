"""Whatever a reply names, it also gives the game's own id for.

Names are for people and change with the language; a program that wants to tell things apart
(is this the same relic as the one I saw last game?) needs the id. Cards always had one
("CARD.BASH"); these tests are for the rest: enemies, powers, relics, potions, and whether a card in the
hand is upgraded.
"""

import re

import pytest

AN_ID = re.compile(r"^[A-Z]+\.[A-Z0-9_]+$")


def first_card(state, name):
    return next(card for card in state["hand"] if card["name"] == name)


class TestIdsInAFight:
    @pytest.fixture
    def fight(self, game):
        game.start(character="Ironclad", seed="ids")
        game.send({"cmd": "set_player", "deck": ["BASH"] * 5, "potions": ["FIRE_POTION"]})
        return game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")

    def test_an_enemy_has_the_id_of_its_kind(self, fight):
        assert [enemy["id"] for enemy in fight["enemies"]] == ["MONSTER.SHRINKER_BEETLE"]

    def test_a_power_on_an_enemy_has_an_id(self, game, fight):
        bash = first_card(fight, "Bash")  # applies Vulnerable

        after = game.act("play_card", card_index=bash["index"], target_index=0)

        assert "POWER.VULNERABLE_POWER" in [power["id"] for power in after["enemies"][0]["powers"]]

    def test_a_power_on_the_player_has_an_id(self, game, fight):
        # The beetle's first move shrinks the player: after the enemy's turn the player carries a power.
        after = game.act("end_turn")

        assert after["player_powers"], after
        assert all(AN_ID.match(power["id"]) and power["id"].startswith("POWER.") for power in after["player_powers"])

    def test_relics_and_potions_of_the_player_have_ids(self, fight):
        assert [relic["id"] for relic in fight["player"]["relics"]] == ["RELIC.BURNING_BLOOD"]
        assert [potion["id"] for potion in fight["player"]["potions"]] == ["POTION.FIRE_POTION"]

    def test_a_card_in_the_hand_says_whether_it_is_upgraded(self, game):
        state = game.start(character="Ironclad", seed="ids")
        game.skip_neow(state)
        game.send({"cmd": "set_player", "deck": ["BASH"] * 5})
        rest = game.enter_room("rest_site")
        smith = next(option for option in rest["options"] if option["option_id"] == "SMITH")
        game.act("choose_option", option_index=smith["index"])
        game.act("select_cards", indices="0")  # the forge upgrades one of the five

        fight = game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")

        assert sorted(card["upgraded"] for card in fight["hand"]) == [False] * 4 + [True]


class TestIdsOutsideAFight:
    def test_what_a_shop_sells_has_ids(self, game):
        game.start(character="Ironclad", seed="ids")
        shop = game.enter_room("shop")

        assert shop["relics"] and shop["potions"]
        assert all(AN_ID.match(relic["id"]) and relic["id"].startswith("RELIC.") for relic in shop["relics"])
        assert all(AN_ID.match(potion["id"]) and potion["id"].startswith("POTION.") for potion in shop["potions"])


class TestIdsForSeveralSeats:
    def test_every_player_entry_has_ids_for_powers_relics_and_potions(self, game):
        game.start_seats(["Ironclad", "Silent"], seed="ids")
        game.send({"cmd": "set_player", "seat": 1, "potions": ["FIRE_POTION"]})
        game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        game.act("end_turn", seat=0)
        after = game.act("end_turn", seat=1)  # the enemy moves: the players now carry its debuff

        players = after["players"]
        assert [[relic["id"] for relic in player["relics"]] for player in players] == [
            ["RELIC.BURNING_BLOOD"], ["RELIC.RING_OF_THE_SNAKE"]]
        assert [potion["id"] for potion in players[1]["potions"]] == ["POTION.FIRE_POTION"]
        carried = [power["id"] for player in players for power in player["powers"] or []]
        assert carried and all(power.startswith("POWER.") for power in carried)
        assert all("upgraded" in card for player in players for card in player["hand"])
