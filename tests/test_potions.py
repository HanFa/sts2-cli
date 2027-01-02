"""A reply says of every potion whether it can be used right now.

In the game a potion's "use" button is greyed out when the potion cannot be used: a potion for fights while
there is no fight, a potion that works by itself (Fairy in a Bottle), any potion once the player has ended the
turn or is dead. `can_use` is that button, so a program need not know these rules.

And `use_potion` on such a potion is refused. It used to be thrown away.
"""

import pytest

PAIR = ["Ironclad", "Silent"]
# Fire Potion is for fights only, Fruit Juice (more max HP) for any time, Fairy in a Bottle works by itself.
THREE_KINDS = ["FIRE_POTION", "FRUIT_JUICE", "FAIRY_IN_A_BOTTLE"]


def can_use(player):
    return {potion["id"]: potion["can_use"] for potion in player["potions"]}


def held(player):
    return [potion["id"] for potion in player["potions"]]


class TestOnePlayer:
    @pytest.fixture
    def outside(self, game):
        """At the first event of a run, holding one potion of each kind."""
        game.start(character="Ironclad", seed="potions")
        game.send({"cmd": "set_player", "potions": THREE_KINDS})
        return game

    def test_outside_a_fight_only_a_potion_for_any_time_can_be_used(self, outside):
        state = outside.send({"cmd": "get_decision"})

        assert can_use(state["player"]) == {
            "POTION.FIRE_POTION": False, "POTION.FRUIT_JUICE": True, "POTION.FAIRY_IN_A_BOTTLE": False}

    def test_in_a_fight_a_potion_for_fights_can_be_used_too(self, outside):
        state = outside.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")

        assert can_use(state["player"]) == {
            "POTION.FIRE_POTION": True, "POTION.FRUIT_JUICE": True, "POTION.FAIRY_IN_A_BOTTLE": False}

    def test_a_potion_with_a_rule_of_its_own_follows_it(self, game):
        # Foul Potion is for any time, but outside a fight only a merchant will take it.
        game.start(character="Ironclad", seed="potions")
        game.send({"cmd": "set_player", "potions": ["FOUL_POTION"]})

        at_an_event = game.send({"cmd": "get_decision"})
        in_a_fight = game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")

        assert can_use(at_an_event["player"]) == {"POTION.FOUL_POTION": False}
        assert can_use(in_a_fight["player"]) == {"POTION.FOUL_POTION": True}

    def test_a_potion_for_fights_is_refused_outside_a_fight_and_kept(self, outside):
        refused = outside.act("use_potion", potion_index=0)

        assert refused["type"] == "error"
        assert "FIRE_POTION cannot be used now" in refused["message"]
        assert held(outside.send({"cmd": "get_decision"})["player"]) == ["POTION." + name for name in THREE_KINDS]

    def test_a_potion_that_works_by_itself_is_refused_in_a_fight_and_kept(self, outside):
        outside.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")

        refused = outside.act("use_potion", potion_index=2)

        assert refused["type"] == "error"
        assert "FAIRY_IN_A_BOTTLE cannot be used now" in refused["message"]
        assert held(outside.send({"cmd": "get_decision"})["player"]) == ["POTION." + name for name in THREE_KINDS]

    def test_a_potion_for_any_time_is_used_outside_a_fight(self, outside):
        before = outside.send({"cmd": "get_decision"})["player"]
        juice = before["potions"][1]

        after = outside.act("use_potion", potion_index=1)["player"]

        assert after["max_hp"] == before["max_hp"] + juice["vars"]["MaxHp"]
        assert held(after) == ["POTION.FIRE_POTION", "POTION.FAIRY_IN_A_BOTTLE"]

    def test_a_potion_for_fights_is_used_in_a_fight(self, outside):
        before = outside.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        fire = before["player"]["potions"][0]

        after = outside.act("use_potion", potion_index=0, target_index=0)

        assert after["enemies"][0]["hp"] == before["enemies"][0]["hp"] - fire["vars"]["Damage"]
        assert held(after["player"]) == ["POTION.FRUIT_JUICE", "POTION.FAIRY_IN_A_BOTTLE"]


class TestTwoSeats:
    @pytest.fixture
    def fight(self, game):
        """In a fight, each of the two players holds a Block Potion."""
        game.start_seats(PAIR, seed="potions")
        for seat in (0, 1):
            game.send({"cmd": "set_player", "seat": seat, "potions": ["BLOCK_POTION"]})
        state = game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        assert state["decision"] == "combat_play", state
        return game

    def test_a_reply_says_it_of_every_players_potions(self, fight):
        state = fight.decision(0)

        assert [can_use(player) for player in state["players"]] == [{"POTION.BLOCK_POTION": True}] * 2

    def test_a_player_who_has_ended_the_turn_cannot_use_a_potion(self, fight):
        state = fight.act("end_turn", seat=1)

        assert [can_use(player) for player in state["players"]] == [
            {"POTION.BLOCK_POTION": True}, {"POTION.BLOCK_POTION": False}]

    def test_a_dead_player_cannot_use_a_potion(self, fight):
        fight.send({"cmd": "set_player", "seat": 0, "hp": 9999, "max_hp": 9999})
        fight.send({"cmd": "set_player", "seat": 1, "hp": 1})
        state = fight.decision(0)
        for _ in range(4):
            if not state["players"][1]["alive"]:
                break
            fight.act("end_turn", seat=0)
            state = fight.act("end_turn", seat=1)
        assert not state["players"][1]["alive"], "The enemy did not attack"

        assert [can_use(player) for player in fight.decision(0)["players"]] == [
            {"POTION.BLOCK_POTION": True}, {"POTION.BLOCK_POTION": False}]
