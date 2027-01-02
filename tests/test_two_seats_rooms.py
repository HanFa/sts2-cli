"""Two seats outside of their turns in a fight: the map, events, rewards, deaths, rest sites, shops, treasure."""

import pytest

from conftest import Game

PAIR = ["Ironclad", "Silent"]


@pytest.fixture
def party(game):
    """A co-op run for Ironclad (seat 0) and Silent (seat 1), still in front of Neow."""
    state = game.start_seats(PAIR, seed="two_seats")
    assert state["type"] == "decision", state
    return game


def to_the_map(game):
    """Each seat takes Neow's first blessing; the party then stands on the map."""
    game.act("choose_option", seat=0, option_index=0)
    state = game.act("choose_option", seat=1, option_index=0)
    assert state["decision"] == "map_select", state
    return state


def sturdy(game, *seats):
    for seat in seats:
        game.send({"cmd": "set_player", "seat": seat, "hp": 9999, "max_hp": 9999})


def win_fight(game, state):
    """Every seat attacks until the fight is over."""
    for _ in range(600):
        if state.get("decision") != "combat_play":
            return state
        attacks = [card for card in state["hand"]
                   if card["can_play"] and card["cost"] <= state["energy"] and card["target_type"] == "AnyEnemy"]
        if attacks and state["enemies"]:
            state = game.act("play_card", seat=state["seat"], card_index=attacks[0]["index"],
                             target_index=state["enemies"][0]["index"])
        else:
            state = game.act("end_turn", seat=state["seat"])
    raise RuntimeError("The fight did not end")


def where(game):
    coord = game.get_map()["current_coord"]
    return coord["col"], coord["row"]


def names(things):
    return [thing["name"] for thing in things]


def potions(state, seat):
    return names(state["players"][seat]["potions"])


def relics(state, seat):
    return names(state["players"][seat]["relics"])


def of(state, key):
    return [player[key] for player in state["players"]]


def titles(state):
    return [o["title"] for o in state["options"]]


def option(state, title):
    return next(o for o in state["options"] if o["title"] == title)["index"]


def rest_option(state, option_id):
    return next(o for o in state["options"] if o["option_id"] == option_id)["index"]


class TestMap:
    def test_a_vote_is_shown_and_the_party_waits_for_the_other_seat(self, party):
        before = to_the_map(party)
        assert before["votes"] == [None, None]
        node = before["choices"][0]

        after = party.act("select_map_node", seat=0, col=node["col"], row=node["row"])

        assert after["decision"] == "map_select", after
        assert after["seat"] == 1
        assert after["seats_to_act"] == [1]
        assert after["votes"] == [{"col": node["col"], "row": node["row"]}, None]
        assert after["context"]["floor"] == before["context"]["floor"]

    def test_the_party_moves_when_every_seat_has_voted(self, party):
        node = to_the_map(party)["choices"][0]
        party.act("select_map_node", seat=0, col=node["col"], row=node["row"])

        after = party.act("select_map_node", seat=1, col=node["col"], row=node["row"])

        assert after["decision"] == "combat_play", after
        assert after["seats_to_act"] == [0, 1]
        assert where(party) == (node["col"], node["row"])

    def test_a_node_out_of_reach_is_refused(self, party):
        to_the_map(party)

        refused = party.act("select_map_node", seat=0, col=6, row=9)

        assert refused["type"] == "error"
        assert party.decision(0)["votes"] == [None, None]

    def test_a_seat_may_change_its_vote_while_the_other_has_not_voted(self, party):
        first, *_, last = to_the_map(party)["choices"]
        party.act("select_map_node", seat=0, col=first["col"], row=first["row"])

        after = party.act("select_map_node", seat=0, col=last["col"], row=last["row"])

        assert after["votes"] == [{"col": last["col"], "row": last["row"]}, None]

    def test_when_the_seats_disagree_the_game_draws_one_of_their_nodes_and_the_same_one_every_time(self, party):
        def disagree(game):
            first, *_, last = to_the_map(game)["choices"]
            game.act("select_map_node", seat=0, col=first["col"], row=first["row"])
            state = game.act("select_map_node", seat=1, col=last["col"], row=last["row"])
            assert state["decision"] == "combat_play", state
            return where(game), {(first["col"], first["row"]), (last["col"], last["row"])}

        drawn, voted = disagree(party)
        assert drawn in voted and len(voted) == 2

        again = Game()
        try:
            again.start_seats(PAIR, seed="two_seats")
            assert disagree(again)[0] == drawn
        finally:
            again.close()


class TestEventOfOnesOwn:
    def test_neow_offers_each_seat_its_own_blessings(self, party):
        first, second = party.decision(0), party.decision(1)

        assert first["event_name"] == second["event_name"] == "Neow"
        assert not set(titles(first)) & set(titles(second))

    def test_a_blessing_goes_to_the_seat_that_took_it(self, party):
        before = party.decision(0)

        after = party.act("choose_option", seat=0, option_index=option(before, "Golden Pearl"))

        assert after["seat"] == 1  # the first seat is done; Neow waits for the other
        assert after["seats_to_act"] == [1]
        assert relics(after, 0) == ["Burning Blood", "Golden Pearl"]
        assert relics(after, 1) == ["Ring of the Snake"]

    def test_each_seat_answers_its_own_copy_of_the_event(self, party):
        first = party.enter_room("event", event="DROWNING_BEACON")

        assert first["decision"] == "event_choice", first
        assert first["seats_to_act"] == [0, 1]
        assert "shared" not in first

        second = party.act("choose_option", seat=0, option_index=option(first, "Bottle"))

        assert second["decision"] == "event_choice", second
        assert second["seat"] == 1
        assert second["seats_to_act"] == [1]
        assert potions(second, 0) == ["Glowwater Potion"]
        assert potions(second, 1) == []

    def test_the_party_leaves_once_every_seat_has_answered(self, party):
        first = party.enter_room("event", event="DROWNING_BEACON")
        party.act("choose_option", seat=0, option_index=option(first, "Bottle"))

        after = party.act("choose_option", seat=1, option_index=option(first, "Bottle"))

        assert after["decision"] == "map_select", after
        assert after["seats_to_act"] == [0, 1]
        assert potions(after, 1) == ["Glowwater Potion"]

    def test_a_seat_may_walk_away_from_its_event(self, party):
        first = party.enter_room("event", event="DROWNING_BEACON")

        waiting = party.act("leave_room", seat=0)

        assert waiting["decision"] == "event_choice", waiting
        assert waiting["seat"] == 1 and waiting["seats_to_act"] == [1]

        after = party.act("choose_option", seat=1, option_index=option(first, "Bottle"))

        assert after["decision"] == "map_select", after
        assert (potions(after, 0), potions(after, 1)) == ([], ["Glowwater Potion"])

    @pytest.mark.parametrize("seat", [0, 1])
    def test_cards_an_event_offers_a_seat_are_that_seats_to_take_or_leave(self, party, seat):
        other = 1 - seat
        first = party.enter_room("event", event="COLORFUL_PHILOSOPHERS")  # three card rewards in a row
        deck = names(first["players"][seat]["deck"])

        offered = party.act("choose_option", seat=seat, option_index=0)

        assert offered["decision"] == "card_reward", offered
        assert offered["seat"] == seat and offered["from_event"] is True
        assert party.decision(other)["decision"] == "event_choice"  # the other seat still has its own choice

        taken = party.act("select_card_reward", seat=seat, card_index=1)

        assert taken["decision"] == "card_reward" and taken["seat"] == seat
        assert names(taken["players"][seat]["deck"]) == deck + [offered["cards"][1]["name"]]
        assert names(taken["cards"]) != names(offered["cards"])

        skipped = party.act("skip_card_reward", seat=seat)

        assert skipped["decision"] == "card_reward" and skipped["seat"] == seat
        assert len(skipped["players"][seat]["deck"]) == len(deck) + 1

        last = party.act("select_card_reward", seat=seat, card_index=0)

        assert last["decision"] == "event_choice", last
        assert last["seat"] == other and last["seats_to_act"] == [other]
        assert names(last["players"][seat]["deck"]) == deck + [offered["cards"][1]["name"], skipped["cards"][0]["name"]]
        assert len(last["players"][other]["deck"]) == len(first["players"][other]["deck"])


class TestSharedEvent:
    def test_the_seats_vote_on_one_event(self, party):
        first = party.enter_room("event", event="JUNGLE_MAZE_ADVENTURE")

        assert first["shared"] is True
        assert first["votes"] == [None, None]
        assert titles(party.decision(1)) == titles(first)

        after = party.act("choose_option", seat=0, option_index=option(first, "Join Forces"))

        assert after["decision"] == "event_choice", after
        assert after["seat"] == 1
        assert after["seats_to_act"] == [1]
        assert after["votes"] == [option(first, "Join Forces"), None]
        assert of(after, "gold") == of(first, "gold")  # nothing happens before every seat has voted

    def test_the_option_voted_for_happens_to_every_player(self, party):
        first = party.enter_room("event", event="JUNGLE_MAZE_ADVENTURE")
        join = option(first, "Join Forces")
        party.act("choose_option", seat=0, option_index=join)

        after = party.act("choose_option", seat=1, option_index=join)

        assert after["decision"] == "map_select", after
        gold_before, gold_after = of(first, "gold"), of(after, "gold")
        assert gold_after[0] > gold_before[0] and gold_after[1] > gold_before[1]
        assert of(after, "hp") == of(first, "hp")  # together they come through unhurt

    def test_an_option_that_asks_each_player_something_asks_each_seat(self, party):
        first = party.enter_room("event", event="MORPHIC_GROVE")
        group = option(first, "Group")
        party.act("choose_option", seat=0, option_index=group)

        asked = party.act("choose_option", seat=1, option_index=group)

        assert asked["decision"] == "card_select", asked
        assert asked["seats_to_act"] == [0, 1]
        decks = of(asked, "deck")
        for seat in (0, 1):
            shown = party.decision(seat)
            assert shown["decision"] == "card_select"
            assert {card["id"] for card in shown["cards"]} <= {card["id"] for card in decks[seat]}

        state = asked
        for _ in range(2):
            picks = ",".join(str(i) for i in range(state["min_select"]))
            state = party.act("select_cards", seat=state["seat"], indices=picks)

        assert state["decision"] == "map_select", state
        for seat in (0, 1):  # each player's chosen cards became other cards
            assert names(state["players"][seat]["deck"]) != names(decks[seat])
            assert len(state["players"][seat]["deck"]) == len(decks[seat])

    def test_a_fight_the_party_votes_for_starts_for_everyone(self, party):
        first = party.enter_room("event", event="DENSE_VEGETATION")
        rest = option(first, "Rest")
        party.act("choose_option", seat=0, option_index=rest)
        state = party.act("choose_option", seat=1, option_index=rest)
        assert titles(state) == ["Fight!"]  # resting in the vegetation wakes what lives there
        assert state["seats_to_act"] == [0, 1]

        party.act("choose_option", seat=0, option_index=0)
        fight = party.act("choose_option", seat=1, option_index=0)

        assert fight["decision"] == "combat_play", fight
        assert fight["seats_to_act"] == [0, 1]


class TestRewards:
    def test_each_seat_chooses_from_its_own_cards_after_a_fight(self, party):
        sturdy(party, 0, 1)
        before = party.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")

        won = win_fight(party, before)

        assert won["decision"] == "card_reward", won
        assert won["seats_to_act"] == [0, 1]
        first, second = party.decision(0), party.decision(1)
        assert not set(names(first["cards"])) & set(names(second["cards"]))
        assert all(after > gold for after, gold in zip(of(won, "gold"), of(before, "gold")))

        taken = party.act("select_card_reward", seat=1, card_index=0)

        assert taken["decision"] == "card_reward", taken
        assert taken["seat"] == 0
        assert taken["seats_to_act"] == [0]
        assert names(taken["players"][1]["deck"])[-1] == second["cards"][0]["name"]
        assert len(taken["players"][0]["deck"]) == len(won["players"][0]["deck"])

        left = party.act("skip_card_reward", seat=0)

        assert left["decision"] == "map_select", left
        assert len(left["players"][0]["deck"]) == len(won["players"][0]["deck"])


class TestDeath:
    @pytest.fixture
    def one_down(self, party):
        """In a fight, the Silent (seat 1) has just died to the enemy's attack."""
        sturdy(party, 0)
        party.send({"cmd": "set_player", "seat": 1, "hp": 1})
        state = party.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        for _ in range(4):
            if not state["players"][1]["alive"]:
                return party
            party.act("end_turn", seat=0)
            state = party.act("end_turn", seat=1)
        raise RuntimeError("The enemy did not attack")

    def test_a_dead_player_is_shown_as_dead_and_the_fight_goes_on(self, one_down):
        state = one_down.decision(0)

        assert state["decision"] == "combat_play", state
        assert of(state, "alive") == [True, False]
        assert state["players"][1]["hp"] == 0
        assert state["seats_to_act"] == [0]

    def test_a_dead_player_has_nothing_to_decide(self, one_down):
        waiting = one_down.decision(1)
        refused = one_down.act("play_card", seat=1, card_index=0, target_index=0)

        assert waiting["decision"] == "waiting"
        assert refused["type"] == "error" and "dead" in refused["message"]

    def test_the_turn_changes_without_the_dead_player(self, one_down):
        before = one_down.decision(0)

        after = one_down.act("end_turn", seat=0)

        assert after["decision"] == "combat_play", after
        assert after["round"] == before["round"] + 1

    def test_a_dead_player_is_back_with_one_hit_point_after_the_fight_and_is_rewarded(self, one_down):
        won = win_fight(one_down, one_down.decision(0))

        assert won["decision"] == "card_reward", won
        assert won["seats_to_act"] == [0, 1]
        assert of(won, "alive") == [True, True]
        assert won["players"][1]["hp"] == 1

    def test_the_run_is_lost_when_every_player_is_dead(self, party):
        for seat in (0, 1):
            party.send({"cmd": "set_player", "seat": seat, "hp": 1})
        state = party.enter_room("combat", encounter="SHRINKER_BEETLE_WEAK")
        for _ in range(4):
            if state["decision"] != "combat_play":
                break
            party.act("end_turn", seat=0)
            state = party.act("end_turn", seat=1)

        assert state["decision"] == "game_over", state
        assert state["victory"] is False
        assert state["seats_to_act"] == []
        assert of(state, "alive") == [False, False]


class TestRestSite:
    @pytest.fixture
    def resting(self, party):
        """Both players are hurt and sit at a rest site."""
        party.send({"cmd": "set_player", "seat": 0, "hp": 40})
        party.send({"cmd": "set_player", "seat": 1, "hp": 20})
        state = party.enter_room("rest_site")
        assert state["decision"] == "rest_site", state
        return party

    def test_each_seat_has_its_own_options_and_mend_is_there_for_two(self, resting):
        first, second = resting.decision(0), resting.decision(1)

        for shown in (first, second):
            assert [o["option_id"] for o in shown["options"]] == ["HEAL", "SMITH", "MEND"]
        assert first["seats_to_act"] == [0, 1]

    def test_resting_heals_the_seat_that_rests(self, resting):
        after = resting.act("choose_option", seat=0, option_index=rest_option(resting.decision(0), "HEAL"))

        assert after["decision"] == "rest_site", after
        assert after["seat"] == 1  # the first seat has used its one option
        assert after["seats_to_act"] == [1]
        assert of(after, "hp") == [64, 20]  # 30% of 80

    def test_mend_heals_the_other_seat(self, resting):
        mend = rest_option(resting.decision(0), "MEND")

        after = resting.act("choose_option", seat=0, option_index=mend, target_seat=1)

        assert after["seats_to_act"] == [1]
        assert of(after, "hp") == [40, 41]  # 30% of 70

    def test_mend_needs_no_target_when_there_is_one_other_player(self, resting):
        mend = rest_option(resting.decision(1), "MEND")

        after = resting.act("choose_option", seat=1, option_index=mend)

        assert after["seats_to_act"] == [0]
        assert of(after, "hp") == [64, 20]

    def test_mend_does_not_heal_the_seat_that_uses_it(self, resting):
        mend = rest_option(resting.decision(0), "MEND")

        refused = resting.act("choose_option", seat=0, option_index=mend, target_seat=0)

        assert refused["type"] == "error"
        assert resting.decision(0)["seats_to_act"] == [0, 1]

    def test_smithing_lets_the_seat_choose_one_of_its_cards(self, resting):
        smith = rest_option(resting.decision(1), "SMITH")

        asked = resting.act("choose_option", seat=1, option_index=smith)

        assert asked["decision"] == "card_select", asked
        assert asked["seat"] == 1
        deck = asked["players"][1]["deck"]
        assert {card["id"] for card in asked["cards"]} <= {card["id"] for card in deck}

        after = resting.act("select_cards", seat=1, indices="0")

        assert after["decision"] == "rest_site", after
        assert after["seats_to_act"] == [0]
        upgraded = [card for card in after["players"][1]["deck"] if card["upgraded"]]
        assert names(upgraded) == [asked["cards"][0]["name"]]
        assert not any(card["upgraded"] for card in after["players"][0]["deck"])

    def test_the_party_leaves_when_every_seat_has_rested(self, resting):
        heal = rest_option(resting.decision(0), "HEAL")
        resting.act("choose_option", seat=0, option_index=heal)

        after = resting.act("choose_option", seat=1, option_index=heal)

        assert after["decision"] == "map_select", after
        assert of(after, "hp") == [64, 41]

    def test_a_seat_may_leave_without_resting(self, resting):
        waiting = resting.act("leave_room", seat=1)

        assert waiting["decision"] == "rest_site", waiting
        assert waiting["seats_to_act"] == [0]

        after = resting.act("choose_option", seat=0, option_index=rest_option(waiting, "HEAL"))

        assert after["decision"] == "map_select", after
        assert of(after, "hp") == [64, 20]

    def test_a_seat_rests_only_once(self, resting):
        heal = rest_option(resting.decision(0), "HEAL")
        resting.act("choose_option", seat=0, option_index=heal)

        again = resting.act("choose_option", seat=0, option_index=heal)

        assert again["players"][0]["hp"] == 64
        assert again["seats_to_act"] == [1]


class TestShop:
    @pytest.fixture
    def shopping(self, party):
        """Both players stand in a shop: the Ironclad is rich, the Silent nearly broke."""
        party.send({"cmd": "set_player", "seat": 0, "gold": 1000})
        party.send({"cmd": "set_player", "seat": 1, "gold": 30})
        state = party.enter_room("shop")
        assert state["decision"] == "shop", state
        return party

    def test_each_seat_has_its_own_stock_and_its_own_gold(self, shopping):
        first, second = shopping.decision(0), shopping.decision(1)

        assert names(first["cards"]) != names(second["cards"])
        assert (first["player"]["gold"], second["player"]["gold"]) == (1000, 30)
        assert first["seats_to_act"] == [0, 1]

    def test_a_seat_buys_with_its_own_gold(self, shopping):
        before = shopping.decision(0)
        card = before["cards"][0]

        after = shopping.act("buy_card", seat=0, card_index=card["index"])

        assert after["decision"] == "shop", after
        assert after["seat"] == 0
        assert of(after, "gold") == [1000 - card["cost"], 30]
        assert names(after["players"][0]["deck"])[-1] == card["name"]
        assert len(after["players"][1]["deck"]) == len(before["players"][1]["deck"])

    def test_a_seat_without_the_gold_is_refused(self, shopping):
        refused = shopping.act("buy_card", seat=1, card_index=0)

        assert refused["type"] == "error"
        assert of(shopping.decision(1), "gold") == [1000, 30]

    def test_the_second_seat_buys_a_relic_and_a_potion(self, shopping):
        shopping.send({"cmd": "set_player", "seat": 1, "gold": 1000})
        before = shopping.decision(1)
        relic, potion = before["relics"][0], before["potions"][0]

        after = shopping.act("buy_relic", seat=1, relic_index=relic["index"])

        assert after["decision"] == "shop", after
        assert relics(after, 1) == ["Ring of the Snake", relic["name"]]
        assert of(after, "gold") == [1000, 1000 - relic["cost"]]

        after = shopping.act("buy_potion", seat=1, potion_index=potion["index"])

        assert potions(after, 1) == [potion["name"]]
        assert potions(after, 0) == []

    def test_a_seat_has_a_card_removed_from_its_own_deck(self, shopping):
        shopping.send({"cmd": "set_player", "seat": 1, "gold": 1000})

        asked = shopping.act("remove_card", seat=1)

        assert asked["decision"] == "card_select", asked
        assert asked["seat"] == 1
        deck = names(asked["players"][1]["deck"])
        assert names(asked["cards"]) == deck

        after = shopping.act("select_cards", seat=1, indices="0")

        assert after["decision"] == "shop", after
        assert names(after["players"][1]["deck"]) == deck[1:]
        assert len(after["players"][0]["deck"]) == len(asked["players"][0]["deck"])

    def test_the_party_stays_until_every_seat_has_left(self, shopping):
        waiting = shopping.act("leave_room", seat=1)

        assert waiting["decision"] == "shop", waiting
        assert waiting["seat"] == 0
        assert waiting["seats_to_act"] == [0]

        refused = shopping.act("buy_card", seat=1, card_index=0)
        assert refused["type"] == "error" and "left the shop" in refused["message"]

        gone = shopping.act("leave_room", seat=0)

        assert gone["decision"] == "map_select", gone
        assert gone["seats_to_act"] == [0, 1]


class TestTreasure:
    @pytest.fixture
    def chest(self, party):
        state = party.enter_room("treasure")
        assert state["decision"] == "treasure", state
        return party

    def test_the_chest_holds_one_relic_for_each_player(self, chest):
        state = chest.decision(0)

        assert len(state["relics"]) == 2
        assert state["picks"] == [None, None]
        assert state["seats_to_act"] == [0, 1]

    def test_a_pick_is_shown_and_nothing_is_handed_out_before_every_seat_has_picked(self, chest):
        after = chest.act("pick_relic", seat=0, relic_index=1)

        assert after["decision"] == "treasure", after
        assert after["seat"] == 1
        assert after["seats_to_act"] == [1]
        assert after["picks"] == [1, None]
        assert relics(after, 0) == ["Burning Blood"]
        assert "relics_awarded" not in after

    def test_each_seat_gets_the_relic_it_picked(self, chest):
        on_offer = names(chest.decision(0)["relics"])
        gold = of(chest.decision(0), "gold")
        chest.act("pick_relic", seat=0, relic_index=1)

        after = chest.act("pick_relic", seat=1, relic_index=0)

        assert after["decision"] == "map_select", after
        assert relics(after, 0) == ["Burning Blood", on_offer[1]]
        assert relics(after, 1) == ["Ring of the Snake", on_offer[0]]
        assert sorted((a["seat"], a["relic"]) for a in after["relics_awarded"]) == [(0, on_offer[1]), (1, on_offer[0])]
        assert all(now > then for now, then in zip(of(after, "gold"), gold))  # the chest's gold, for each
        assert "relics_awarded" not in chest.decision(0)  # told once

    def test_a_relic_both_seats_want_goes_to_one_and_the_other_gets_the_one_left(self, chest):
        on_offer = names(chest.decision(0)["relics"])
        chest.act("pick_relic", seat=0, relic_index=0)

        after = chest.act("pick_relic", seat=1, relic_index=0)

        got = {a["seat"]: a["relic"] for a in after["relics_awarded"]}
        assert sorted(got.values()) == sorted(on_offer)
        how = {a["relic"]: a["how"] for a in after["relics_awarded"]}
        assert how[on_offer[0]] == "FoughtOver" and how[on_offer[1]] == "ConsolationPrize"
        for seat in (0, 1):
            assert relics(after, seat)[-1] == got[seat]

    def test_a_seat_may_take_nothing(self, chest):
        on_offer = names(chest.decision(0)["relics"])
        chest.act("pick_relic", seat=0, relic_index=1)

        after = chest.act("skip_relic", seat=1)

        assert after["decision"] == "map_select", after
        assert relics(after, 0) == ["Burning Blood", on_offer[1]]
        assert relics(after, 1) == ["Ring of the Snake"]

    def test_leaving_the_chest_is_taking_nothing(self, chest):
        chest.act("pick_relic", seat=0, relic_index=0)

        after = chest.act("leave_room", seat=1)

        assert after["decision"] == "map_select", after
        assert relics(after, 1) == ["Ring of the Snake"]
        assert len(relics(after, 0)) == 2

    def test_a_seat_picks_only_once(self, chest):
        chest.act("pick_relic", seat=0, relic_index=1)

        refused = chest.act("pick_relic", seat=0, relic_index=0)

        assert refused["type"] == "error"
        assert chest.decision(1)["picks"] == [1, None]


class TestNextAct:
    def test_beating_the_boss_takes_the_party_to_the_next_act_healed(self, party):
        for seat in (0, 1):
            party.send({"cmd": "set_player", "seat": seat, "hp": 400, "max_hp": 500})
        state = party.enter_room("combat", encounter="VANTOM_BOSS")
        assert state["context"]["act"] == 1

        state = win_fight(party, state)
        assert all(hp < 400 for hp in of(state, "hp"))  # the boss has hurt both
        while state["decision"] == "card_reward":
            state = party.act("skip_card_reward", seat=state["seat"])

        assert state["decision"] == "map_select", state
        assert state["context"]["act"] == 2
        assert state["seats_to_act"] == [0, 1]
        assert all(hp > 400 for hp in of(state, "hp"))
