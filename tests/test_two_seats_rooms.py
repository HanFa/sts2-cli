"""Two seats outside of fights: the map, events, rewards, rest sites, shops and treasure rooms."""

import pytest

from conftest import Game

PAIR = ["Ironclad", "Silent"]


@pytest.fixture
def party(game):
    """A co-op run for Ironclad (seat 0) and Silent (seat 1), still in front of Neow."""
    state = game.start_seats(PAIR, seed="two_seats")
    assert state["type"] == "decision", state
    return game


def potions(state, seat):
    return [potion["name"] for potion in state["players"][seat]["potions"]]


def option(state, title):
    return next(o for o in state["options"] if o["title"] == title)["index"]


class TestEventOfOnesOwn:
    def test_each_seat_answers_its_own_copy_of_the_event(self, party):
        first = party.enter_room("event", event="DROWNING_BEACON")

        assert first["decision"] == "event_choice", first
        assert first["seats_to_act"] == [0, 1]
        assert "shared" not in first

        second = party.act("choose_option", seat=0, option_index=option(first, "Bottle"))

        assert second["decision"] == "event_choice", second
        assert second["seat"] == 1  # the first seat is done; the event waits for the other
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
