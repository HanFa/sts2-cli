"""Tests for shop scenarios."""
import pytest

from conftest import Game


class TestShopStructure:
    def test_shop_fields(self, game):
        state = game.start(seed="ss1")
        game.skip_neow(state)
        state = game.enter_room("shop")
        assert state["decision"] == "shop"
        assert "cards" in state
        assert "relics" in state
        assert "potions" in state
        assert "card_removal_cost" in state

    def test_shop_cards_have_description(self, game):
        state = game.start(seed="ss2")
        game.skip_neow(state)
        state = game.enter_room("shop")
        for card in state["cards"]:
            assert isinstance(card["name"], str)
            assert "description" in card
            assert "cost" in card
            assert "type" in card
            assert "card_cost" in card

    def test_shop_cards_have_upgrade_preview(self, game):
        state = game.start(seed="ss3")
        game.skip_neow(state)
        state = game.enter_room("shop")
        has_upgrade = any(c.get("after_upgrade") for c in state["cards"])
        assert has_upgrade

    def test_shop_relics_have_description(self, game):
        state = game.start(seed="ss4")
        game.skip_neow(state)
        state = game.enter_room("shop")
        for r in state["relics"]:
            assert isinstance(r["name"], str)
            assert "description" in r

    def test_shop_potions_have_description(self, game):
        state = game.start(seed="ss5")
        game.skip_neow(state)
        state = game.enter_room("shop")
        for p in state["potions"]:
            assert isinstance(p["name"], str)
            assert "description" in p


class TestShopBuy:
    def test_buy_card_reduces_gold(self, game):
        state = game.start(seed="sb1")
        game.skip_neow(state)
        game.set_player(gold=999)
        state = game.enter_room("shop")
        gold_before = state["player"]["gold"]
        deck_before = state["player"]["deck_size"]
        stocked = [c for c in state["cards"] if c.get("is_stocked")]
        assert stocked
        card = stocked[0]
        state = game.act("buy_card", card_index=card["index"])
        if state.get("decision") == "shop":
            assert state["player"]["gold"] < gold_before
            assert state["player"]["deck_size"] == deck_before + 1

    def test_buy_insufficient_gold(self, game):
        state = game.start(seed="sb2")
        game.skip_neow(state)
        game.set_player(gold=0)
        state = game.enter_room("shop")
        stocked = [c for c in state["cards"] if c.get("is_stocked")]
        if stocked:
            state = game.act("buy_card", card_index=stocked[0]["index"])
            assert state.get("type") == "error"

    def test_buy_relic_answers_with_the_shop_and_the_relic_is_bought(self, game):
        state = game.start(seed="shop_relic")
        game.skip_neow(state)
        game.set_player(gold=999)
        state = game.enter_room("shop")
        relic = state["relics"][0]
        relics_before = [r["name"] for r in state["player"]["relics"]]

        state = game.act("buy_relic", relic_index=relic["index"])

        # The answer used to be an error, "Object reference not set...", although the relic was bought.
        assert state.get("type") != "error", state.get("message")
        assert state["decision"] == "shop"
        assert state["player"]["gold"] == 999 - relic["cost"]
        assert [r["name"] for r in state["player"]["relics"]] == relics_before + [relic["name"]]
        assert state["relics"][relic["index"]]["is_stocked"] is False

    def test_buy_potion_is_not_logged_as_a_failure(self, tmp_path):
        log = tmp_path / "host.log"
        with open(log, "w") as stderr:
            game = Game(stderr=stderr)
            try:
                state = game.start(seed="shop_relic")
                game.skip_neow(state)
                game.set_player(gold=999)
                state = game.enter_room("shop")
                potion = state["potions"][0]
                potions_before = [p["name"] for p in state["player"]["potions"]]

                state = game.act("buy_potion", potion_index=potion["index"])
            finally:
                game.close()

        assert state["decision"] == "shop"
        assert state["player"]["gold"] == 999 - potion["cost"]
        assert [p["name"] for p in state["player"]["potions"]] == potions_before + [potion["name"]]
        assert [line for line in log.read_text().splitlines() if "Buy potion failed" in line] == []

    def test_leave_shop(self, game):
        state = game.start(seed="sb3")
        game.skip_neow(state)
        state = game.enter_room("shop")
        state = game.act("leave_room")
        assert state["decision"] == "map_select"


class TestShopRemove:
    def test_remove_card_flow(self, game):
        state = game.start(seed="sr1")
        game.skip_neow(state)
        game.set_player(gold=999)
        state = game.enter_room("shop")
        deck_before = state["player"]["deck_size"]
        state = game.act("remove_card")
        # Should trigger card_select
        if state["decision"] == "card_select":
            state = game.act("select_cards", indices="0")
            # Should return to shop with deck_size - 1
            if state.get("decision") == "shop":
                assert state["player"]["deck_size"] == deck_before - 1
