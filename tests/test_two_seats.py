"""Two players, called seats, in one co-op run, both driven through the JSON protocol."""

import pytest

from conftest import Game

PAIR = ["Ironclad", "Silent"]


@pytest.fixture
def seats(game):
    """A co-op run for Ironclad (seat 0) and Silent (seat 1), standing in its first fight."""
    state = game.start_seats(PAIR, seed="two_seats")
    assert state["type"] == "decision", state
    state = game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
    assert state["decision"] == "combat_play", state
    return game


def enemy_hp(state):
    return [enemy["hp"] for enemy in state["enemies"]]


def ids(cards):
    return {card["id"] for card in cards}


def first_card(state, name):
    return next(card for card in state["hand"] if card["name"] == name)


class TestStart:
    def test_every_character_gets_a_seat(self, game):
        state = game.start_seats(PAIR, seed="two_seats")

        assert state["type"] == "decision", state
        assert [p["name"] for p in state["players"]] == ["The Ironclad", "The Silent"]
        assert [p["seat"] for p in state["players"]] == [0, 1]

    def test_the_first_decision_is_for_the_first_seat_and_the_other_seat_has_one_too(self, game):
        state = game.start_seats(PAIR, seed="two_seats")

        assert state["decision"] == "event_choice"  # Neow, who offers each player their own blessing
        assert state["seat"] == 0
        assert state["seats_to_act"] == [0, 1]
        assert state["player"]["name"] == "The Ironclad"

    def test_an_unknown_character_is_refused(self, game):
        state = game.start_seats(["Ironclad", "Nobody"], seed="two_seats")

        assert state["type"] == "error"
        assert "Nobody" in state["message"]

    def test_a_single_seat_run_says_nothing_about_seats(self, game):
        state = game.start(character="Silent", seed="two_seats")

        assert state["decision"] == "event_choice"
        assert "seat" not in state and "players" not in state and "seats_to_act" not in state


class TestGetDecision:
    def test_each_seat_is_shown_its_own_decision(self, seats):
        first, second = seats.decision(0), seats.decision(1)

        assert (first["seat"], second["seat"]) == (0, 1)
        assert first["player"]["name"] == "The Ironclad"
        assert second["player"]["name"] == "The Silent"
        for shown in (first, second):  # each holds cards of its own deck, and the two decks share none
            assert ids(shown["hand"]) <= ids(shown["player"]["deck"])
        assert not ids(first["hand"]) & ids(second["hand"])

    def test_asking_changes_nothing(self, seats):
        before = seats.decision(1)
        seats.decision(0)
        after = seats.decision(1)

        assert after == before

    def test_a_seat_that_does_not_exist_is_refused(self, seats):
        state = seats.decision(2)

        assert state["type"] == "error"


class TestCombat:
    def test_enemies_have_more_hp_than_against_one_player(self, seats):
        alone = Game()
        try:
            alone.start(character="Ironclad", seed="two_seats")
            solo = alone.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        finally:
            alone.close()

        together = seats.decision(0)

        assert [e["name"] for e in together["enemies"]] == [e["name"] for e in solo["enemies"]]
        assert together["enemies"][0]["max_hp"] > solo["enemies"][0]["max_hp"]

    def test_every_player_is_shown_in_combat(self, seats):
        state = seats.decision(0)

        ironclad, silent = state["players"]
        assert (ironclad["hp"], silent["hp"]) == (80, 70)
        assert (ironclad["energy"], silent["energy"]) == (3, 3)
        assert (len(ironclad["hand"]), len(silent["hand"])) == (5, 7)  # Ring of the Snake: two more on the first turn
        assert ids(silent["hand"]) <= ids(silent["deck"])
        assert (ironclad["ended_turn"], silent["ended_turn"]) == (False, False)

    def test_the_second_seat_plays_a_card(self, seats):
        before = seats.decision(1)
        strike = first_card(before, "Strike")

        after = seats.act("play_card", seat=1, card_index=strike["index"], target_index=0)

        assert after["decision"] == "combat_play", after
        assert after["seat"] == 1  # the seat that acted keeps the floor while it has something to decide
        assert enemy_hp(after)[0] == enemy_hp(before)[0] - strike["stats"]["damage"]
        assert after["energy"] == before["energy"] - strike["cost"]
        assert len(after["hand"]) == len(before["hand"]) - 1
        assert after["players"][0]["energy"] == 3  # the other player's energy is their own

    def test_an_action_without_a_seat_is_for_the_seat_of_the_last_reply(self, seats):
        shown = seats.decision(1)
        strike = first_card(shown, "Strike")

        after = seats.act("play_card", card_index=strike["index"], target_index=0)

        assert after["seat"] == 1
        assert len(after["hand"]) == len(shown["hand"]) - 1

    def test_the_enemy_turn_waits_for_every_seat(self, seats):
        before = seats.decision(0)

        waiting = seats.act("end_turn", seat=0)

        assert waiting["decision"] == "combat_play", waiting
        assert waiting["seat"] == 1  # the first seat has nothing left to decide this turn
        assert waiting["seats_to_act"] == [1]
        assert waiting["round"] == before["round"]
        assert [p["ended_turn"] for p in waiting["players"]] == [True, False]

        after = seats.act("end_turn", seat=1)

        assert after["decision"] == "combat_play", after
        assert after["round"] == before["round"] + 1
        assert after["seats_to_act"] == [0, 1]
        assert [p["ended_turn"] for p in after["players"]] == [False, False]
        assert [len(p["hand"]) for p in after["players"]] == [5, 5]

    def test_the_enemy_acts_between_the_turns(self, seats):
        before = seats.decision(0)
        assert before["enemies"][0]["intents"][0]["type"] == "DebuffStrong"  # Shrinker Beetle opens with Shrink

        seats.act("end_turn", seat=0)
        after = seats.act("end_turn", seat=1)

        powers = [[power["name"] for power in player["powers"] or []] for player in after["players"]]
        assert powers == [["Shrink"], ["Shrink"]]

    def test_a_seat_that_ended_its_turn_cannot_play_on(self, seats):
        seats.act("end_turn", seat=0)

        refused = seats.act("play_card", seat=0, card_index=0, target_index=0)

        assert refused["type"] == "error"
        assert "ended its turn" in refused["message"]

    def test_a_seat_takes_back_the_end_of_its_turn_while_the_other_still_plays(self, seats):
        seats.act("end_turn", seat=0)

        back = seats.act("undo_end_turn", seat=0)

        assert back["decision"] == "combat_play", back
        assert back["seats_to_act"] == [0, 1]
        assert [p["ended_turn"] for p in back["players"]] == [False, False]
        strike = first_card(seats.decision(0), "Strike")
        played = seats.act("play_card", seat=0, card_index=strike["index"], target_index=0)
        assert played["decision"] == "combat_play" and played["seat"] == 0

    def test_a_turn_that_was_not_ended_cannot_be_taken_back(self, seats):
        refused = seats.act("undo_end_turn", seat=1)

        assert refused["type"] == "error"

    def test_a_card_choice_of_one_seat_holds_up_the_fight_for_the_other(self, game):
        seats = game
        seats.start_seats(PAIR, seed="two_seats")
        seats.send({"cmd": "set_player", "seat": 1, "deck": ["SURVIVOR"] + ["STRIKE_SILENT"] * 6})
        seats.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        survivor = first_card(seats.decision(1), "Survivor")  # gain block, then discard a card of one's choice

        asked = seats.act("play_card", seat=1, card_index=survivor["index"])

        assert asked["decision"] == "card_select", asked
        assert asked["seat"] == 1
        assert asked["seats_to_act"] == [1]
        assert seats.decision(0)["decision"] == "waiting"

        strike = first_card(seats.decision(1)["players"][0], "Strike")
        refused = seats.act("play_card", seat=0, card_index=strike["index"], target_index=0)
        assert refused["type"] == "error" and "Seat 1 has a choice to make first" in refused["message"]

        chosen = seats.act("select_cards", seat=1, indices="0")

        assert chosen["decision"] == "combat_play", chosen
        assert chosen["seats_to_act"] == [0, 1]
        assert len(chosen["players"][1]["hand"]) == 7 - 2  # Survivor and the discarded card are gone

    def test_each_seat_is_shown_the_damage_the_enemy_intends_for_it(self, game):
        game.start_seats(PAIR, seed="two_seats")
        game.send({"cmd": "set_player", "seat": 1, "potions": ["GHOST_IN_A_JAR"]})  # Intangible: all damage is 1
        game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        game.act("end_turn", seat=0)
        attacking = game.act("end_turn", seat=1)
        assert attacking["enemies"][0]["intents"] == [{"type": "Attack", "damage": 7}]

        game.act("use_potion", seat=1, potion_index=0)

        assert game.decision(0)["enemies"][0]["intents"] == [{"type": "Attack", "damage": 7}]
        assert game.decision(1)["enemies"][0]["intents"] == [{"type": "Attack", "damage": 1}]

        game.act("end_turn", seat=0)
        after = game.act("end_turn", seat=1)

        assert [p["hp"] for p in after["players"]] == [80 - 7, 70 - 1]


class TestAllies:
    @pytest.fixture
    def allies(self, game):
        """In a fight: the Ironclad holds only Believe in You (an ally gains energy), the Silent a Block Potion."""
        game.start_seats(PAIR, seed="two_seats")
        game.send({"cmd": "set_player", "seat": 0, "deck": ["BELIEVE_IN_YOU"] * 6})
        game.send({"cmd": "set_player", "seat": 1, "potions": ["BLOCK_POTION"]})
        state = game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        assert state["decision"] == "combat_play", state
        return game

    def test_a_card_for_an_ally_is_played_on_the_other_player(self, allies):
        before = allies.decision(0)
        card = before["hand"][0]
        assert (card["name"], card["target_type"]) == ("Believe in You", "AnyAlly")

        after = allies.act("play_card", seat=0, card_index=0, target_seat=1)

        assert after["decision"] == "combat_play", after
        assert [p["energy"] for p in after["players"]] == [3 - card["cost"], 3 + card["stats"]["energy"]]
        assert len(after["hand"]) == len(before["hand"]) - 1

    def test_with_one_other_player_the_ally_need_not_be_named(self, allies):
        after = allies.act("play_card", seat=0, card_index=0)

        assert after["players"][1]["energy"] > 3

    def test_a_card_for_an_ally_cannot_be_played_on_oneself(self, allies):
        refused = allies.act("play_card", seat=0, card_index=0, target_seat=0)

        assert refused["type"] == "error"
        assert [p["energy"] for p in allies.decision(0)["players"]] == [3, 3]

    def test_a_seat_that_does_not_exist_cannot_be_the_target(self, allies):
        refused = allies.act("play_card", seat=0, card_index=0, target_seat=2)

        assert refused["type"] == "error"
        assert len(allies.decision(0)["hand"]) == 5

    def test_a_potion_is_used_on_the_other_player(self, allies):
        potion = allies.decision(1)["player"]["potions"][0]
        assert potion["target_type"] == "AnyPlayer"

        after = allies.act("use_potion", seat=1, potion_index=0, target_seat=0)

        assert [p["block"] for p in after["players"]] == [potion["vars"]["Block"], 0]
        assert after["players"][1]["potions"] == []

    def test_a_potion_is_for_its_user_when_no_seat_is_named(self, allies):
        after = allies.act("use_potion", seat=1, potion_index=0)

        assert [p["block"] for p in after["players"]] == [0, 12]


class TestCharacters:
    def test_what_only_one_character_has_is_shown_for_its_seat(self, game):
        game.start_seats(["Defect", "Necrobinder"], seed="two_seats")
        state = game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")

        defect, necrobinder = state["players"]
        assert defect["orb_slots"] == 3 and "osty" not in defect
        assert necrobinder["osty"]["alive"] is True and "orbs" not in necrobinder
        assert "orbs" in game.decision(0) and "osty" in game.decision(1)

    def test_the_same_character_may_sit_in_both_seats(self, game):
        state = game.start_seats(["Regent", "Regent"], seed="two_seats")
        state = game.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")

        assert [p["name"] for p in state["players"]] == ["The Regent", "The Regent"]
        assert [p["stars"] for p in state["players"]] == [3, 3]
        assert state["seats_to_act"] == [0, 1]


class TestThreeSeats:
    @pytest.fixture
    def trio(self, game):
        state = game.start_seats(["Ironclad", "Silent", "Defect"], seed="three_seats")
        assert state["seats_to_act"] == [0, 1, 2], state
        return game

    def test_the_enemy_turn_waits_for_all_three(self, trio):
        trio.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        trio.act("end_turn", seat=2)

        waiting = trio.act("end_turn", seat=0)

        assert waiting["decision"] == "combat_play", waiting
        assert (waiting["seat"], waiting["seats_to_act"], waiting["round"]) == (1, [1], 1)

        after = trio.act("end_turn", seat=1)

        assert (after["round"], after["seats_to_act"]) == (2, [0, 1, 2])

    def test_with_two_other_players_the_one_to_mend_must_be_named(self, trio):
        for seat in range(3):
            trio.send({"cmd": "set_player", "seat": seat, "hp": 20})
        state = trio.enter_room("rest_site")
        mend = next(o["index"] for o in state["options"] if o["option_id"] == "MEND")

        refused = trio.act("choose_option", seat=0, option_index=mend)

        assert refused["type"] == "error" and "target_seat" in refused["message"]

        after = trio.act("choose_option", seat=0, option_index=mend, target_seat=2)

        hp = [p["hp"] for p in after["players"]]
        assert hp[:2] == [20, 20] and hp[2] > 20
        assert after["seats_to_act"] == [1, 2]
