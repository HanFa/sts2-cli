using HarmonyLib;
using MegaCrit.Sts2.Core.Combat;
using MegaCrit.Sts2.Core.Commands;
using MegaCrit.Sts2.Core.Context;
using MegaCrit.Sts2.Core.Entities.Cards;
using MegaCrit.Sts2.Core.Entities.Creatures;
using MegaCrit.Sts2.Core.Entities.Players;
using MegaCrit.Sts2.Core.Entities.RestSite;
using MegaCrit.Sts2.Core.Entities.TreasureRelicPicking;
using MegaCrit.Sts2.Core.GameActions;
using MegaCrit.Sts2.Core.GameActions.Multiplayer;
using MegaCrit.Sts2.Core.Map;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.Multiplayer.Game;
using MegaCrit.Sts2.Core.Multiplayer.Messages.Game;
using MegaCrit.Sts2.Core.Multiplayer.Messages.Game.Sync;
using MegaCrit.Sts2.Core.Multiplayer.Serialization;
using MegaCrit.Sts2.Core.Rewards;
using MegaCrit.Sts2.Core.Rooms;
using MegaCrit.Sts2.Core.Runs;
using MegaCrit.Sts2.Core.TestSupport;

namespace Sts2Headless;

/// <summary>
/// Co-op: several players, called seats, in one run, every one of them played through this process.
///
/// The game runs as the host of a multiplayer game (see <see cref="SeatsNetService"/>). Seat 0 is the
/// player the game calls local, and is driven the way the single player is. The other seats are the
/// players whose clients would be elsewhere: what such a client would tell the host, the simulator tells it.
///
/// A decision belongs to one seat. A reply names the seat it is for, lists the seats that have something
/// to decide, and shows every player. When no seat has anything left to decide, the party moves on.
/// </summary>
public partial class RunSimulator
{
    /// <summary>What one player is in the middle of.</summary>
    internal sealed class Seat
    {
        public int Index;
        public Player Player = null!;
        public readonly HeadlessCardSelector Selector = new();

        // An event option the player chose, until all of it has run (it may stop to ask them something).
        public Task? EventOptionTask;
        // The same for a rest site option.
        public Task? RestSiteOption;
        // The same for something bought in a shop (a card removal asks which card, some relics ask on pickup).
        public Task? Purchase;

        // Rewards of the fight just won.
        public List<Reward>? PendingRewards;
        public CardReward? PendingCardReward;
        public readonly Queue<CardReward> MoreCardRewards = new();
        public bool RewardsProcessed;
        public int GoldBeforeCombat;
        public int LastKnownHp;

        // Packs to choose one of (Scroll Boxes).
        public IReadOnlyList<IReadOnlyList<CardModel>>? PendingBundles;
        public TaskCompletionSource<IEnumerable<CardModel>>? PendingBundleTcs;

        // Co-op only, from here on.

        // The player has left the shop, rested, or otherwise has nothing more to do in this room.
        public bool DoneWithRoom;

        // Reward sets the game has offered this player and that are still open, newest last.
        // Only for seats other than the first: the game takes the first seat's rewards through its own test hook.
        public readonly List<RewardsSet> Offered = new();
        // Rewards of those sets that were left where they are: skipped, or impossible to take.
        public readonly HashSet<Reward> OfferedLeft = new();
        // A reward of the newest set that is being taken and has stopped to ask the player something.
        public Reward? OfferedInFlight;
        // The card reward of the newest set that the player has to decide on.
        public CardReward? OfferedCardReward;
        // Set once the game is waiting for the player's pick from that card reward: the id of the choice it waits for.
        public uint? OfferedChoiceId;
    }

    // Every seat of a co-op run, in player order. Null in a single-player run.
    private Seat[]? _seats;
    private SeatsNetService? _net;
    // The last vote on a shared event, which makes the game start the drawn option for every player in turn.
    private Task? _sharedVote;
    // The treasure chest's rewards for the whole party.
    private Task? _partyTask;
    private bool _treasureOpened;
    private List<Dictionary<string, object?>>? _treasureResult;
    private bool _victory;
    // Player summaries already made for the reply being built.
    private Dictionary<Player, Dictionary<string, object?>>? _summaries;

    private static object? GetField(object obj, string fieldName) =>
        obj.GetType().GetField(fieldName, NonPublic)?.GetValue(obj);

    /// <summary>Give every player of the run a seat. Called as soon as the run exists.</summary>
    private void SeatPlayers(SeatsNetService? net)
    {
        _seat.Player = _runState!.Players[0];
        _net = net;
        // An action that stopped for a player's choice goes on when that player's client says so.
        // With this flag the game says so itself for every player, not only for the local one.
        TestFlags.ShouldSendResumeForRemotePlayers = net != null;
        if (net == null) return;

        _seats = _runState.Players.Select((player, i) => new Seat { Index = i, Player = player }).ToArray();
        _seat = _seats[0];
        net.Sent += OnHostMessage;
    }

    private Seat? SeatOf(Player player) => _seats?.FirstOrDefault(seat => seat.Player == player);

    /// <summary>
    /// When every player has ended the turn, each client tells the host that it is ready for the enemy turn,
    /// and the enemies wait for all of them. The game does this for the local player only, so do it for the rest.
    /// </summary>
    private void OnHostMessage(INetMessage message)
    {
        if (message is not ActionEnqueuedMessage { action: NetReadyToBeginEnemyTurnAction } enqueued) return;
        if (enqueued.playerId != SeatsNetService.FirstSeatNetId || _seats == null) return;
        foreach (var seat in _seats.Skip(1))
            RunManager.Instance.ActionQueueSet.EnqueueWithoutSynchronizing(new ReadyToBeginEnemyTurnAction(seat.Player));
    }

    // ─── Commands ───

    /// <summary>What the given seat has to decide right now. Changes nothing in the run.</summary>
    public Dictionary<string, object?> GetDecision(int? seatIndex)
    {
        try
        {
            if (_runState == null) return Error("No run in progress");
            if (_seats == null)
                return seatIndex is null or 0 ? DetectDecisionPoint() : Error($"No seat {seatIndex}: this run has one player, seat 0");
            if (seatIndex != null)
            {
                if (seatIndex < 0 || seatIndex >= _seats.Length) return NoSuchSeat(seatIndex);
                _seat = _seats[seatIndex.Value];
            }
            return DetectSeatsDecision(onlyThisSeat: true);
        }
        catch (Exception ex) { return ErrorWithTrace("get_decision failed", ex); }
    }

    private Dictionary<string, object?> NoSuchSeat(object? named) =>
        Error($"No seat {named}: this run has seats 0 to {_seats!.Length - 1}");

    /// <summary>The seat a debug command is for: the one it names, else the first.</summary>
    private Player? PlayerOfSeat(int? seatIndex)
    {
        if (_seats == null) return seatIndex is null or 0 ? _runState!.Players[0] : null;
        if (seatIndex == null) return _seats[0].Player;
        return seatIndex >= 0 && seatIndex < _seats.Length ? _seats[seatIndex.Value].Player : null;
    }

    private Dictionary<string, object?> ExecuteSeatAction(string action, Dictionary<string, object?>? args)
    {
        // An action is for the seat it names, else for the seat the last reply was for.
        if (args != null && args.TryGetValue("seat", out var named) && named != null)
        {
            if (named is not int index || index < 0 || index >= _seats!.Length) return NoSuchSeat(named);
            _seat = _seats[index];
        }
        var seat = _seat;
        var player = seat.Player;

        if (_combatTurnTimedOut)
        {
            _syncCtx.Pump();
            if (FightIsStalled()) return SeatsTurnTimeoutState();
            // Surface recovery before accepting another action, as in a single-player run.
            _combatTurnTimedOut = false;
            return DetectSeatsDecision();
        }

        switch (action)
        {
            case "select_map_node":
                return VoteForMapNode(seat, args);
            case "play_card":
                return WhyNotInFight(seat) ?? DoPlayCard(player, args);
            case "end_turn":
                return SeatEndTurn(seat);
            case "undo_end_turn":
                return SeatUndoEndTurn(seat);
            case "use_potion":
                return (CombatManager.Instance.IsInProgress ? WhyNotInFight(seat) : null) ?? DoUsePotion(player, args);
            case "discard_potion":
                return DoDiscardPotion(player, args);
            case "choose_option":
                return SeatChooseOption(seat, args);
            case "select_card_reward":
                return SeatSelectCardReward(seat, args);
            case "skip_card_reward":
                return SeatSkipCardReward(seat);
            case "select_bundle":
                return DoSelectBundle(player, args);
            case "select_cards":
                return DoSelectCards(player, args);
            case "skip_select":
                return DoSkipSelect(player);
            case "buy_card":
                return WhyNotInShop(seat) ?? DoBuyCard(player, args);
            case "buy_relic":
                return WhyNotInShop(seat) ?? SeatBuyRelic(seat, args);
            case "buy_potion":
                return WhyNotInShop(seat) ?? DoBuyPotion(player, args);
            case "remove_card":
                return WhyNotInShop(seat) ?? SeatRemoveCard(seat);
            case "pick_relic":
                return SeatPickRelic(seat, args, skip: false);
            case "skip_relic":
                return SeatPickRelic(seat, args, skip: true);
            case "leave_room":
            case "proceed":
                return SeatLeaveRoom(seat);
            default:
                return Error($"Unknown action: {action}");
        }
    }

    // ─── Replies ───

    private static bool HasPrompt(Seat seat) =>
        seat.Selector.HasPending || seat.Selector.HasPendingReward ||
        (seat.PendingBundles != null && seat.PendingBundleTcs is { Task.IsCompleted: false }) ||
        seat.OfferedCardReward != null || seat.OfferedInFlight != null;

    /// <summary>
    /// The reply to a command in a co-op run: the decision of the seat being served if it has one,
    /// else of the first seat that has one. When no seat has one, the party moves on until one does.
    /// </summary>
    private Dictionary<string, object?> DetectSeatsDecision(bool onlyThisSeat = false)
    {
        for (var moves = 0; moves < 30; moves++)
        {
            Settle();

            if (_seats!.All(seat => seat.Player.Creature.IsDead))
                return SeatReply(SeatsGameOverState(false), Array.Empty<Seat>());
            if (_victory)
                return SeatReply(SeatsGameOverState(true), Array.Empty<Seat>());

            var decisions = _seats.Select(DecisionOf).ToArray();
            var toAct = _seats.Where(seat => decisions[seat.Index] != null).ToList();
            if (toAct.Count > 0)
            {
                if (decisions[_seat.Index] == null)
                {
                    if (onlyThisSeat) return SeatReply(WaitingState(), toAct);
                    _seat = toAct[0];
                }
                return SeatReply(decisions[_seat.Index]!, toAct);
            }

            var stuck = MoveOn();
            if (stuck != null) return stuck;
        }
        return Error("The run does not reach a decision: no seat has anything to decide and the party cannot move on.");
    }

    /// <summary>Build the reply for the seat being served and say where every seat stands.</summary>
    private Dictionary<string, object?> SeatReply(Func<Dictionary<string, object?>> describe, IReadOnlyCollection<Seat> toAct)
    {
        // The game works out what a player sees, such as the damage an enemy intends, for the local player.
        var local = LocalContext.NetId;
        LocalContext.NetId = _seat.Player.NetId;
        _summaries = new();
        try
        {
            var reply = describe();
            reply["seat"] = _seat.Index;
            reply["seats_to_act"] = toAct.Select(seat => seat.Index).ToList();
            reply["players"] = _seats!.Select(PlayerState).ToList();
            if (_treasureResult != null)
            {
                reply["relics_awarded"] = _treasureResult;
                _treasureResult = null;
            }
            return reply;
        }
        finally
        {
            _summaries = null;
            LocalContext.NetId = local;
        }
    }

    private Dictionary<string, object?> SeatReply(Dictionary<string, object?> reply, IReadOnlyCollection<Seat> toAct) =>
        SeatReply(() => reply, toAct);

    private Dictionary<string, object?> PlayerSummary(Player player)
    {
        if (_summaries == null) return DescribePlayer(player);
        if (!_summaries.TryGetValue(player, out var summary))
        {
            _summaries[player] = summary = DescribePlayer(player);
            // BUG-005 again: the engine gives a dead player their hit points back.
            if (player.Creature.IsDead) summary["hp"] = 0;
        }
        return new Dictionary<string, object?>(summary);
    }

    /// <summary>One entry of "players": the player's summary, and in a fight what they hold and whether they are done.</summary>
    private Dictionary<string, object?> PlayerState(Seat seat)
    {
        var player = seat.Player;
        var state = PlayerSummary(player);
        state["seat"] = seat.Index;
        state["alive"] = !player.Creature.IsDead;

        var pcs = player.PlayerCombatState;
        var combat = CombatManager.Instance.DebugOnlyGetState();
        if (!CombatManager.Instance.IsInProgress || pcs == null || combat == null) return state;

        var enemies = combat.Enemies?.Where(e => e != null && e.IsAlive).ToList() ?? new();
        var powers = player.Creature.Powers?.Select(pw => new Dictionary<string, object?>
        {
            ["name"] = _loc.Power(pw.Id.Entry),
            ["description"] = _loc.Bilingual("powers", pw.Id.Entry + ".description"),
            ["amount"] = pw.Amount,
        }).ToList();
        state["energy"] = pcs.Energy;
        state["max_energy"] = pcs.MaxEnergy;
        state["hand"] = HandState(player, enemies);
        state["powers"] = powers?.Count > 0 ? powers : null;
        state["draw_pile_count"] = pcs.DrawPile?.Cards?.Count ?? 0;
        state["discard_pile_count"] = pcs.DiscardPile?.Cards?.Count ?? 0;
        state["ended_turn"] = CombatManager.Instance.IsPlayerReadyToEndTurn(player);
        AddCharacterMechanics(state, player);
        return state;
    }

    private Dictionary<string, object?> WaitingState() => new()
    {
        ["type"] = "decision",
        ["decision"] = "waiting",
        ["context"] = RunContext(),
        ["player"] = PlayerSummary(_seat.Player),
    };

    private Dictionary<string, object?> SeatsGameOverState(bool victory) => new()
    {
        ["type"] = "decision",
        ["decision"] = "game_over",
        ["context"] = RunContext(),
        ["victory"] = victory,
        ["player"] = PlayerSummary(_seat.Player),
        ["act"] = _runState!.CurrentActIndex + 1,
        ["floor"] = _runState.ActFloor,
    };

    // ─── Where each seat stands ───

    /// <summary>
    /// Let what the last command started run until it has ended or waits for a player's answer.
    ///
    /// Game code started for a player runs on other threads, and the game is not written for two of its
    /// threads to work at once. So this returns only when each player's code has ended or is parked on
    /// something that player must answer: another seat having a prompt open is no reason to stop waiting.
    /// </summary>
    private void Settle()
    {
        var deadline = Environment.TickCount64 + 3000;
        while (true)
        {
            _syncCtx.Pump();
            WaitForActionExecutor();
            AdoptSharedEventOptions();

            // A card reward of the first seat is the one prompt that holds its thread instead of releasing it.
            var held = _seats!.Any(seat => seat.Selector.HasPendingReward);
            var running = StillRunning(ref _sharedVote, held, "The vote on the shared event");
            running |= StillRunning(ref _partyTask, _seats.Any(HasPrompt), "Opening the treasure chest");
            foreach (var seat in _seats)
            {
                bool offered;
                lock (seat.Offered) offered = seat.Offered.Count > 0;
                var parked = HasPrompt(seat) || offered;
                running |= StillRunning(ref seat.EventOptionTask, parked, $"The event option of seat {seat.Index}");
                running |= StillRunning(ref seat.Purchase, parked, $"The purchase of seat {seat.Index}");

                var rested = seat.RestSiteOption;
                if (rested is { IsCompleted: true })
                {
                    seat.RestSiteOption = null;
                    if (rested.IsFaulted)
                        Log($"Rest site option of seat {seat.Index} failed: {rested.Exception?.GetBaseException().Message}");
                    // Whatever the option did, it is the one thing a player does at a rest site. An option
                    // that was called off (no card picked to upgrade) leaves the player where they were.
                    if (rested is not Task<bool> { IsCompletedSuccessfully: true, Result: false })
                        seat.DoneWithRoom = true;
                }
                else if (rested != null && !parked) running = true;
            }

            if (!running)
            {
                // Only now, with every thread of the game at rest, take rewards on the players' behalf.
                if (TakeOfferedRewards()) continue;
                foreach (var seat in _seats)
                    if (seat.PendingCardReward == null && seat.MoreCardRewards.Count > 0)
                        seat.PendingCardReward = seat.MoreCardRewards.Dequeue();
                _syncCtx.Pump();
                return;
            }
            if (Environment.TickCount64 >= deadline)
                throw new TimeoutException("A choice did not finish or reach the next prompt within 3 seconds");
            Thread.Sleep(1);
        }
    }

    /// <summary>
    /// The option of a shared event runs once per player, each run started by the game. Follow each as the
    /// event option of that player's seat.
    /// </summary>
    private void AdoptSharedEventOptions()
    {
        if (_runState!.CurrentRoom is not EventRoom || _sharedVote is { IsCompleted: false }) return;
        if (GetField(RunManager.Instance.EventSynchronizer, "_playerEvents") is not System.Collections.IList events) return;
        foreach (var seat in _seats!)
        {
            var slot = _runState.GetPlayerSlotIndex(seat.Player);
            if (seat.EventOptionTask != null || slot < 0 || slot >= events.Count || events[slot] is not { } state) continue;
            if (state.GetType().GetField("lastOptionTask")?.GetValue(state) is Task { IsCompleted: false } option)
                seat.EventOptionTask = option;
        }
    }

    /// <summary>
    /// True while the task still runs and is not waiting for an answer. A task that has ended is forgotten,
    /// and its failure surfaces instead of the old state being shown again.
    /// </summary>
    private bool StillRunning(ref Task? task, bool waitsForAnswer, string what)
    {
        if (task == null) return false;
        if (!task.IsCompleted) return !waitsForAnswer;
        var ended = task;
        task = null;
        if (ended.IsFaulted)
            throw new InvalidOperationException($"{what} failed: {ended.Exception?.GetBaseException().Message}", ended.Exception?.GetBaseException());
        return false;
    }

    /// <summary>What the seat has to decide now, as the function that describes it; null when nothing.</summary>
    private Func<Dictionary<string, object?>>? DecisionOf(Seat seat)
    {
        var player = seat.Player;

        // What the game has stopped to ask the player comes before anything else they could do.
        if (seat.PendingBundles != null && seat.PendingBundleTcs is { Task.IsCompleted: false })
            return () => BundleSelectState(player);
        if (seat.Selector.HasPendingReward)
            return () => OfferedCardsState(player);
        if (seat.OfferedCardReward != null)
            return () => OfferedCardRewardState(seat);
        if (seat.Selector.HasPending && seat.Selector.PendingOptions != null)
            return () => CardSelectState(player);
        if (seat.OfferedInFlight != null)
            return null;
        if (seat.PendingCardReward != null)
            return () => CardRewardState(player, _runState!.CurrentRoom as CombatRoom);

        switch (_runState!.CurrentRoom)
        {
            case null or MapRoom:
                if (RunManager.Instance.MapSelectionSynchronizer.GetVote(player).HasValue) return null;
                return MapVoteState;

            case CombatRoom:
                return CanAct(seat) && !_seats!.Any(HasPrompt) ? () => CombatPlayState(player) : null;

            case EventRoom:
            {
                if (seat.DoneWithRoom || _sharedVote != null || seat.EventOptionTask != null) return null;
                var sync = RunManager.Instance.EventSynchronizer;
                var ev = EventOf(player);
                if (ev == null || ev.IsFinished || ev.CurrentOptions == null || ev.CurrentOptions.Count == 0) return null;
                if (sync.IsShared && sync.GetPlayerVote(player).HasValue) return null;
                return () => SeatEventState(seat, ev);
            }

            case RestSiteRoom:
            {
                if (seat.DoneWithRoom) return null;
                var options = RunManager.Instance.RestSiteSynchronizer.GetOptionsForPlayer(player);
                if (options == null || options.Count == 0) return null;
                return () => RestSiteOptionsState(player, options);
            }

            case MerchantRoom merchantRoom:
                if (seat.DoneWithRoom) return null;
                return () => ShopState(merchantRoom, player);

            case TreasureRoom:
            {
                var relics = RunManager.Instance.TreasureRoomRelicSynchronizer;
                if (seat.DoneWithRoom || relics.CurrentRelics == null || relics.CurrentRelics.Count == 0) return null;
                if (relics.GetPlayerVote(player).voteReceived) return null;
                return () => TreasureChoiceState(seat);
            }

            default:
                return null;
        }
    }

    /// <summary>No seat has anything to decide: take the party to where one does. Returns an error when that fails.</summary>
    private Dictionary<string, object?>? MoveOn()
    {
        var room = _runState!.CurrentRoom;
        switch (room)
        {
            case CombatRoom combatRoom when !CombatManager.Instance.IsInProgress:
            {
                var unrewarded = _seats!.Where(seat => !seat.RewardsProcessed).ToList();
                foreach (var seat in unrewarded) TakeCombatRewards(seat, combatRoom);
                if (unrewarded.Count == 0) LeaveCombat(combatRoom);
                return null;
            }

            case CombatRoom:
                // The fight goes on but nobody can act: the turn is changing hands.
                if (!WaitForSomeoneToAct(afterTurnStart: false)) return null;
                _combatTurnTimedOut = true;
                return SeatsTurnTimeoutState();

            case EventRoom:
                Log("Every player is done with the event, proceeding");
                LeaveRoom(room);
                return null;

            case MerchantRoom:
            case RestSiteRoom:
                LeaveRoom(room);
                return null;

            case TreasureRoom treasureRoom:
                return LeaveTreasure(treasureRoom);

            default:
            {
                var votes = RunManager.Instance.MapSelectionSynchronizer;
                var voted = string.Join(", ", _seats!.Select(seat => votes.GetVote(seat.Player) is { } vote ? Describe(vote.coord) : "none"));
                return Error($"No seat has anything to decide in {room?.GetType().Name ?? "no room"} at {Describe(_runState.CurrentMapCoord)} (map votes: {voted}).");
            }
        }
    }

    private void LeaveRoom(AbstractRoom room)
    {
        // The game lets the party out of a shop or a rest site once every player's client has said it is leaving.
        // It says so itself for the local player only.
        var here = RunManager.Instance.RunLocationTargetedBuffer.CurrentLocation;
        foreach (var seat in _seats!.Skip(1))
        {
            if (room is RestSiteRoom) _net!.Receive(new RestSiteSkippedMessage { Location = here }, seat.Player.NetId);
            if (room is MerchantRoom) _net!.Receive(new ExitingMerchantRoomMessage { Location = here }, seat.Player.NetId);
        }
        ResetSeatsForRoom();
        ForceToMap();
        _syncCtx.Pump();
        WaitForActionExecutor();
    }

    /// <summary>Forget what the seats were doing in the room the party is leaving.</summary>
    private void ResetSeatsForRoom()
    {
        foreach (var seat in _seats!)
        {
            seat.RewardsProcessed = false;
            seat.PendingCardReward = null;
            seat.PendingRewards = null;
            seat.MoreCardRewards.Clear();
            seat.DoneWithRoom = false;
            seat.LastKnownHp = seat.Player.Creature?.CurrentHp ?? 0;
        }
        _treasureOpened = false;
    }

    // ─── Map ───

    private Dictionary<string, object?> MapVoteState()
    {
        var state = MapSelectState();
        var votes = RunManager.Instance.MapSelectionSynchronizer;
        // Where each seat wants to go. The party moves once every seat has voted; the game draws among the votes.
        state["votes"] = _seats!.Select(seat => votes.GetVote(seat.Player) is { } vote
            ? new Dictionary<string, object?> { ["col"] = (int)vote.coord.col, ["row"] = (int)vote.coord.row }
            : null).ToList();
        return state;
    }

    private Dictionary<string, object?> VoteForMapNode(Seat seat, Dictionary<string, object?>? args)
    {
        if (args == null || !args.ContainsKey("col") || !args.ContainsKey("row"))
            return Error("select_map_node requires 'col' and 'row'");
        if (_runState!.CurrentRoom is not (null or MapRoom))
            return Error("The party is not on the map");

        var col = Convert.ToInt32(args["col"]);
        var row = Convert.ToInt32(args["row"]);
        var reachable = MapSelectState().TryGetValue("choices", out var listed) && listed is List<Dictionary<string, object?>> choices
            && choices.Any(choice => Equals(choice["col"], col) && Equals(choice["row"], row));
        if (!reachable)
            return Error($"Map node ({col},{row}) cannot be reached from here");

        var votes = RunManager.Instance.MapSelectionSynchronizer;
        var last = _seats!.Where(other => other != seat).All(other => votes.GetVote(other.Player).HasValue);
        if (last)
        {
            // BUG-013: let pending actions (relic sessions, etc.) complete before entering a new room
            WaitForActionExecutor();
            _syncCtx.Pump();
            ResetSeatsForRoom();
        }

        Log($"Seat {seat.Index} votes for map coord ({col},{row})");
        var from = _runState.CurrentMapCoord;
        var source = (MapLocation)GetField(votes, "_acceptingVotesFromSource")!;
        votes.PlayerVotedForMapCoord(seat.Player, source,
            new MapVote { coord = new MapCoord((byte)col, (byte)row), mapGenerationCount = votes.MapGenerationCount });
        _syncCtx.Pump();
        WaitForActionExecutor();

        // The move runs as a game action, and a failed action is only logged.
        if (last && _runState.CurrentRoom is null or MapRoom && Equals(_runState.CurrentMapCoord, from))
            return Error($"Every seat has voted but the party did not move from {Describe(from)}; see stderr for the game's log.");
        return DetectSeatsDecision();
    }

    private static string Describe(MapCoord? coord) => coord is { } c ? $"({c.col},{c.row})" : "the start";

    // ─── Fights ───

    private bool CanAct(Seat seat) =>
        CombatManager.Instance.IsInProgress && !seat.Player.Creature.IsDead &&
        seat.Player.PlayerCombatState?.Phase == PlayerTurnPhase.Play &&
        !CombatManager.Instance.IsPlayerReadyToEndTurn(seat.Player);

    /// <summary>Why the seat cannot act in the fight right now; null when it can.</summary>
    private Dictionary<string, object?>? WhyNotInFight(Seat seat)
    {
        if (!CombatManager.Instance.IsInProgress) return Error("Not in combat");
        if (seat.Player.Creature.IsDead) return Error($"Seat {seat.Index} is dead");
        // An action in progress holds up every later one until the player it asked has answered.
        if (_seats!.FirstOrDefault(other => other != seat && HasPrompt(other)) is { } asked)
            return Error($"Seat {asked.Index} has a choice to make first");
        if (CombatManager.Instance.IsPlayerReadyToEndTurn(seat.Player))
            return Error($"Seat {seat.Index} has ended its turn");
        return null;
    }

    /// <summary>The fight goes on, yet no seat can act, none is being asked anything, and not everyone is dead.</summary>
    private bool FightIsStalled() =>
        CombatManager.Instance.IsInProgress && !_seats!.Any(CanAct) && !_seats.Any(HasPrompt) &&
        !_seats.All(seat => seat.Player.Creature.IsDead);

    /// <summary>
    /// Wait for the turn to change hands: until a seat can act or is asked something, or the fight is over.
    /// Returns true when none of that happened in 5 seconds.
    /// </summary>
    private bool WaitForSomeoneToAct(bool afterTurnStart)
    {
        // Keep yield suppression on through multi-hit attacks and the bounded wait, as for a single player.
        YieldPatches.SuppressYield = true;
        try
        {
            var deadline = Environment.TickCount64 + 5000;
            while (true)
            {
                _syncCtx.Pump();
                if (!CombatManager.Instance.IsInProgress || _seats!.Any(HasPrompt)) return false;
                if (_seats.All(seat => seat.Player.Creature.IsDead)) return false;
                if ((!afterTurnStart || _turnStarted.IsSet) && _seats.Any(CanAct)) return false;
                if (Environment.TickCount64 >= deadline) return FightIsStalled();
                Thread.Sleep(5);
            }
        }
        finally
        {
            YieldPatches.SuppressYield = false;
        }
    }

    private Dictionary<string, object?> SeatEndTurn(Seat seat)
    {
        // A pending prompt must be answered first, whoever it is for (#61).
        if (_seats!.Any(HasPrompt) || !CombatManager.Instance.IsInProgress)
            return DetectSeatsDecision();
        if (WhyNotInFight(seat) is { } refusal) return refusal;

        WaitForActionExecutor();
        var last = _seats.Where(other => other != seat)
            .All(other => CombatManager.Instance.IsPlayerReadyToEndTurn(other.Player));
        Log($"Seat {seat.Index} ends its turn (round={CombatManager.Instance.DebugOnlyGetState()?.RoundNumber ?? 0}, last={last})");
        _turnStarted.Reset();
        _combatEnded.Reset();

        // The enemies move once every player has ended the turn. Until then a player may take it back.
        PlayerCmd.EndTurn(seat.Player, canBackOut: true);
        if (last && WaitForSomeoneToAct(afterTurnStart: true))
        {
            _combatTurnTimedOut = true;
            return SeatsTurnTimeoutState();
        }
        return DetectSeatsDecision();
    }

    private Dictionary<string, object?> SeatUndoEndTurn(Seat seat)
    {
        var combat = CombatManager.Instance;
        if (!combat.IsInProgress) return Error("Not in combat");
        if (!combat.IsPlayerReadyToEndTurn(seat.Player)) return Error($"Seat {seat.Index} has not ended its turn");
        if (combat.AllPlayersReadyToEndTurn() || !combat.CanUnEndTurn(seat.Player))
            return Error($"Seat {seat.Index} can no longer take back the end of its turn");
        combat.TryUndoReadyToEndTurn(seat.Player);
        return DetectSeatsDecision();
    }

    private Dictionary<string, object?> SeatsTurnTimeoutState()
    {
        var response = CombatTurnTimeoutState(_seat.Player);
        response["seat"] = _seat.Index;
        response["player_phases"] = _seats!.Select(seat => seat.Player.PlayerCombatState?.Phase.ToString()).ToList();
        return response;
    }

    /// <summary>The creature of the seat named by 'target_seat'; null with no error when none is named.</summary>
    private Creature? NamedSeatTarget(Dictionary<string, object?>? args, out Dictionary<string, object?>? error)
    {
        error = null;
        if (_seats == null || args == null || !args.TryGetValue("target_seat", out var named) || named == null) return null;
        if (named is not int index || index < 0 || index >= _seats.Length)
        {
            error = NoSuchSeat(named);
            return null;
        }
        return _seats[index].Player.Creature;
    }

    /// <summary>
    /// The player a card or potion that targets a player is aimed at: the seat named by 'target_seat',
    /// else the only choice there is. Returns false with an error when the aim is not allowed or not clear.
    /// </summary>
    private bool TryAimAtPlayer(Player user, string what, TargetType targetType, Dictionary<string, object?>? args,
        out Creature? target, out Dictionary<string, object?>? error)
    {
        target = NamedSeatTarget(args, out error);
        if (error != null) return false;
        if (_seats == null) return true;

        if (target != null)
        {
            if (target.IsDead)
                error = Error($"{what} cannot target a dead player");
            else if (targetType == TargetType.AnyAlly && target == user.Creature)
                error = Error($"{what} targets another player (AnyAlly), not its own");
            return error == null;
        }

        if (targetType == TargetType.AnyPlayer)
        {
            target = user.Creature;  // the game's own default
            return true;
        }
        var allies = _seats.Select(seat => seat.Player.Creature).Where(c => c != user.Creature && c.IsAlive).ToList();
        if (allies.Count == 1) target = allies[0];
        else if (allies.Count > 1)
            error = Error($"{what} targets another player (AnyAlly); 'target_seat' is required when several are alive ({allies.Count}).");
        return error == null;
    }

    // ─── Rewards ───

    /// <summary>Give the seat what the fight it just won pays: gold, relics and potions at once, cards for it to choose.</summary>
    private void TakeCombatRewards(Seat seat, CombatRoom combatRoom)
    {
        var player = seat.Player;
        seat.RewardsProcessed = true;
        seat.GoldBeforeCombat = player.Gold;
        try
        {
            var rewardsSet = new RewardsSet(player).WithRewardsFromRoom(combatRoom);
            rewardsSet.GenerateWithoutOffering().GetAwaiter().GetResult();
            _syncCtx.Pump();
            seat.PendingRewards = rewardsSet.Rewards;
            foreach (var reward in rewardsSet.Rewards)
            {
                if (reward is CardReward cards)
                {
                    seat.MoreCardRewards.Enqueue(cards);
                    continue;
                }
                try { reward.SelectUnsynchronized().GetAwaiter().GetResult(); _syncCtx.Pump(); }
                catch (Exception ex) { Log($"Auto-collect reward of seat {seat.Index}: {ex.Message}"); }
            }
        }
        catch (Exception ex) { Log($"Generate rewards of seat {seat.Index}: {ex.Message}"); }
    }

    private void LeaveCombat(CombatRoom combatRoom)
    {
        if (combatRoom.RoomType != RoomType.Boss)
        {
            LeaveRoom(combatRoom);
            return;
        }
        // The boss of the last act has no next act (#81).
        if (_runState!.CurrentActIndex >= 2)
        {
            Log($"Final boss defeated (Act {_runState.CurrentActIndex + 1}), reporting victory");
            _victory = true;
            return;
        }
        Log("Boss defeated, entering next act");
        ResetSeatsForRoom();
        RunManager.Instance.EnterNextAct().GetAwaiter().GetResult();
        _syncCtx.Pump();
        WaitForActionExecutor();
        HealBetweenActs();
    }

    /// <summary>The game offered this player a set of rewards. Seats other than the first take theirs through us.</summary>
    private void OnRewardsOffered(RewardsSet set)
    {
        var seat = SeatOf(set.Player);
        if (seat == null || seat.Index == 0) return;
        lock (seat.Offered) seat.Offered.Add(set);
    }

    /// <summary>
    /// Go through the rewards the game has offered to the seats other than the first, as their own clients would:
    /// take what needs no decision, stop at a card reward for the seat to decide, and close a set when nothing is left in it.
    /// Returns true when something was done.
    /// </summary>
    private bool TakeOfferedRewards()
    {
        var sets = RunManager.Instance.RewardsSetSynchronizer;
        var progressed = false;
        foreach (var seat in _seats!)
        {
            while (true)
            {
                RewardsSet? set;
                lock (seat.Offered) set = seat.Offered.Count > 0 ? seat.Offered[^1] : null;
                if (set == null) break;

                if (sets.IsRewardsSetCompleted(set))
                {
                    // The game closes a set itself once its last reward is taken: nothing of it is open any more.
                    lock (seat.Offered) seat.Offered.Remove(set);
                    seat.OfferedInFlight = null;
                    seat.OfferedCardReward = null;
                    seat.OfferedChoiceId = null;
                    progressed = true;
                    continue;
                }
                if (seat.OfferedCardReward != null) break;

                if (seat.OfferedInFlight is { } inFlight)
                {
                    if (!inFlight.SuccessfullySelected && (seat.Selector.HasPending || seat.PendingBundleTcs is { Task.IsCompleted: false }))
                        break;  // taking it has stopped to ask the player something
                    if (!inFlight.SuccessfullySelected) seat.OfferedLeft.Add(inFlight);
                    seat.OfferedInFlight = null;
                    progressed = true;
                    continue;
                }

                var next = set.Rewards.FirstOrDefault(reward => !reward.SuccessfullySelected && !seat.OfferedLeft.Contains(reward));
                progressed = true;
                if (next == null)
                {
                    // Like leaving the rewards screen: what was not taken is skipped, and the set is over.
                    sets.HandleRewardSetSkippedMessage(new RewardSetSkippedMessage { setId = set.Id }, seat.Player.NetId);
                    continue;
                }
                if (next is CardReward cards)
                {
                    seat.OfferedCardReward = cards;
                    seat.OfferedChoiceId = null;
                    Log($"Card reward pending for seat {seat.Index}");
                    break;
                }
                seat.OfferedInFlight = next;
                sets.HandleRewardSelectedMessage(
                    new RewardSelectedMessage { setId = set.Id, rewardIndex = set.Rewards.IndexOf(next) }, seat.Player.NetId);
                _syncCtx.Pump();
                WaitForActionExecutor();
            }
        }
        return progressed;
    }

    private Dictionary<string, object?> OfferedCardRewardState(Seat seat)
    {
        var state = CardsOnOfferState(seat.Player, seat.OfferedCardReward!.Cards.ToList());
        state["can_skip"] = true;
        return state;
    }

    private Dictionary<string, object?> SeatSelectCardReward(Seat seat, Dictionary<string, object?>? args)
    {
        if (seat.OfferedCardReward == null || seat.Selector.HasPendingReward)
            return DoSelectCardReward(seat.Player, args);

        if (args == null || !args.ContainsKey("card_index"))
            return Error("select_card_reward requires 'card_index'");
        var index = Convert.ToInt32(args["card_index"]);
        var count = seat.OfferedCardReward.Cards.Count();
        if (index < 0 || index >= count)
            return Error($"Invalid card index {index}, {count} cards available");
        AnswerOfferedCardReward(seat, index);
        return DetectSeatsDecision();
    }

    private Dictionary<string, object?> SeatSkipCardReward(Seat seat)
    {
        if (seat.OfferedCardReward == null || seat.Selector.HasPendingReward)
            return DoSkipCardReward(seat.Player);
        AnswerOfferedCardReward(seat, null);
        return DetectSeatsDecision();
    }

    /// <summary>
    /// Answer the card reward the game offered the seat: the index of the card taken, or null to take none.
    /// The game asks the player's client for the pick and waits for it as a "player choice".
    /// </summary>
    private void AnswerOfferedCardReward(Seat seat, int? cardIndex)
    {
        var reward = seat.OfferedCardReward!;
        var player = seat.Player;
        var choices = RunManager.Instance.PlayerChoiceSynchronizer;
        var slot = _runState!.GetPlayerSlotIndex(player);
        uint NextChoiceId() => slot < choices.ChoiceIds.Count ? choices.ChoiceIds[slot] : 0u;

        if (seat.OfferedChoiceId == null)
        {
            if (cardIndex == null)
            {
                // Not even looked at: it stays in the set, and is skipped with the set.
                Log($"Seat {seat.Index} skips the offered card reward");
                seat.OfferedLeft.Add(reward);
                seat.OfferedCardReward = null;
                return;
            }
            // Open the reward: the game then waits for this player's choice, whose id is the next one it hands out.
            var set = seat.Offered[^1];
            seat.OfferedChoiceId = NextChoiceId();
            RunManager.Instance.RewardsSetSynchronizer.HandleRewardSelectedMessage(
                new RewardSelectedMessage { setId = set.Id, rewardIndex = set.Rewards.IndexOf(reward) }, player.NetId);
        }

        var answered = seat.OfferedChoiceId.Value;
        Log($"Seat {seat.Index} answers the offered card reward: {cardIndex?.ToString() ?? "skip"}");
        choices.ReceiveReplayChoice(player, answered, PlayerChoiceResult.FromIndex(cardIndex).ToNetData());
        _syncCtx.Pump();
        WaitForActionExecutor();

        // Some relics let the player take more than one card: then the game asks again.
        if (cardIndex != null && NextChoiceId() > answered + 1 && reward.Cards.Any())
        {
            seat.OfferedChoiceId = answered + 1;
            return;
        }
        if (!reward.SuccessfullySelected) seat.OfferedLeft.Add(reward);
        seat.OfferedCardReward = null;
        seat.OfferedChoiceId = null;
    }

    // ─── Events ───

    private static EventModel? EventOf(Player player)
    {
        try { return RunManager.Instance.EventSynchronizer?.GetEventForPlayer(player); }
        catch (ArgumentOutOfRangeException) { return null; }  // no event has begun
    }

    private Dictionary<string, object?> SeatEventState(Seat seat, EventModel ev)
    {
        var state = EventOptionsState(ev, seat.Player);
        var sync = RunManager.Instance.EventSynchronizer;
        if (sync.IsShared)
        {
            // One event for the whole party: every seat votes, and the game draws the option among the votes.
            state["shared"] = true;
            state["votes"] = _seats!.Select(other => sync.GetPlayerVote(other.Player) is { } vote ? (object?)(int)vote : null).ToList();
        }
        return state;
    }

    private Dictionary<string, object?> SeatChooseOption(Seat seat, Dictionary<string, object?>? args)
    {
        if (args == null || !args.ContainsKey("option_index"))
            return Error("choose_option requires 'option_index'");
        var optionIndex = Convert.ToInt32(args["option_index"]);
        var player = seat.Player;

        if (_runState!.CurrentRoom is RestSiteRoom)
            return SeatChooseRestOption(seat, optionIndex, args);
        if (_runState.CurrentRoom is not EventRoom)
            return DetectSeatsDecision();

        // A stale choice must not start another option while the last one still runs or waits for an answer.
        if (seat.EventOptionTask != null || _sharedVote != null || HasPrompt(seat) || seat.DoneWithRoom)
            return DetectSeatsDecision();
        var ev = EventOf(player);
        if (ev == null || ev.IsFinished)
            return DetectSeatsDecision();
        var options = ev.CurrentOptions;
        if (options == null || optionIndex < 0 || optionIndex >= options.Count)
            return Error($"Invalid option index {optionIndex}, {options?.Count ?? 0} options available");

        var sync = RunManager.Instance.EventSynchronizer;
        if (!sync.IsShared)
        {
            Log($"Seat {seat.Index} chooses event option {optionIndex}");
            seat.EventOptionTask = Track(Task.Run(() => options[optionIndex].Chosen()));
            return DetectSeatsDecision();
        }

        var vote = typeof(EventSynchronizer).GetMethod("PlayerVotedForSharedOptionIndex", NonPublic)!;
        var page = (uint)GetField(sync, "_pageIndex")!;
        var last = _seats!.Where(other => other != seat).All(other => sync.GetPlayerVote(other.Player).HasValue);
        Log($"Seat {seat.Index} votes for shared event option {optionIndex} (last={last})");
        if (!last)
            vote.Invoke(sync, new object[] { player, (uint)optionIndex, page });
        else
            // The last vote makes the game draw an option and start it for every player. Off the main thread,
            // because the first seat's run of it may hold its thread on a card reward.
            _sharedVote = Track(Task.Run(() => vote.Invoke(sync, new object[] { player, (uint)optionIndex, page })));
        return DetectSeatsDecision();
    }

    // ─── Rest sites ───

    private Dictionary<string, object?> SeatChooseRestOption(Seat seat, int optionIndex, Dictionary<string, object?> args)
    {
        if (seat.DoneWithRoom || seat.RestSiteOption != null || HasPrompt(seat))
            return DetectSeatsDecision();
        var player = seat.Player;
        var sync = RunManager.Instance.RestSiteSynchronizer;
        var options = sync.GetOptionsForPlayer(player);
        if (optionIndex < 0 || optionIndex >= options.Count)
            return Error($"Invalid option index {optionIndex}, {options.Count} options available");
        var option = options[optionIndex];
        if (!option.IsEnabled)
            return Error($"Rest site option {option.OptionId} is not available to seat {seat.Index}");
        Log($"Rest site: seat {seat.Index} chooses option {optionIndex} ({option.OptionId})");

        var choose = typeof(RestSiteSynchronizer).GetMethod("ChooseOption", NonPublic)!;
        Task<bool> Choose() => seat.Index == 0
            ? sync.ChooseLocalOption(optionIndex)
            : (Task<bool>)choose.Invoke(sync, new object[] { player, optionIndex })!;

        if (option is not MendRestSiteOption)
        {
            // Run on a background thread so a card selection (SMITH) can pause it.
            seat.RestSiteOption = Track(Task.Run(Choose));
            return DetectSeatsDecision();
        }

        // MEND heals another player. The game asks the owner's client whom, and for the local player that is a
        // targeting screen that does not exist here. So it is told the owner is elsewhere, and given the answer.
        var target = NamedSeatTarget(args, out var error);
        if (error != null) return error;
        if (target == null)
        {
            var others = _seats!.Where(other => other != seat).ToList();
            if (others.Count != 1) return Error("MEND heals another player: 'target_seat' is required");
            target = others[0].Player.Creature;
        }
        if (target == player.Creature) return Error("MEND heals another player, not its own");
        var targetPlayer = _seats!.First(other => other.Player.Creature == target).Player;

        var choices = RunManager.Instance.PlayerChoiceSynchronizer;
        var slot = _runState!.GetPlayerSlotIndex(player);
        var choiceId = slot < choices.ChoiceIds.Count ? choices.ChoiceIds[slot] : 0u;
        var local = LocalContext.NetId;
        Task<bool> mend;
        try
        {
            if (seat.Index == 0) LocalContext.NetId = targetPlayer.NetId;
            mend = (Task<bool>)choose.Invoke(sync, new object[] { player, optionIndex })!;
        }
        finally { LocalContext.NetId = local; }
        choices.ReceiveReplayChoice(player, choiceId, PlayerChoiceResult.FromPlayerId(targetPlayer.NetId).ToNetData());
        seat.RestSiteOption = Track(mend);
        return DetectSeatsDecision();
    }

    // ─── Shops ───

    private Dictionary<string, object?>? WhyNotInShop(Seat seat)
    {
        if (_runState!.CurrentRoom is not MerchantRoom) return Error("Not in a shop");
        if (seat.DoneWithRoom) return Error($"Seat {seat.Index} has left the shop");
        // What the seat bought last is still asking it something.
        return seat.Purchase != null || HasPrompt(seat) ? DetectSeatsDecision() : null;
    }

    private Dictionary<string, object?> SeatBuyRelic(Seat seat, Dictionary<string, object?>? args)
    {
        if (args == null || !args.ContainsKey("relic_index"))
            return Error("buy_relic requires 'relic_index'");
        var index = Convert.ToInt32(args["relic_index"]);
        var stock = RunManager.Instance.MerchantSynchronizer.GetInventoryFor(seat.Player);
        if (index < 0 || index >= stock.RelicEntries.Count) return Error($"Invalid relic index {index}");
        var entry = stock.RelicEntries[index];
        if (!entry.IsStocked) return Error("Relic already purchased");
        if (seat.Player.Gold < entry.Cost) return Error("Not enough gold");

        Log($"Seat {seat.Index} buys relic {entry.Model!.GetType().Name} for {entry.Cost}g");
        seat.Purchase = Track(Task.Run(() => entry.OnTryPurchaseUnsynchronized(stock, false)));
        return DetectSeatsDecision();
    }

    private Dictionary<string, object?> SeatRemoveCard(Seat seat)
    {
        var stock = RunManager.Instance.MerchantSynchronizer.GetInventoryFor(seat.Player);
        var removal = stock.CardRemovalEntry;
        if (removal == null || !removal.IsStocked) return Error("No card removal available");
        if (seat.Player.Gold < removal.Cost) return Error("Not enough gold");

        Log($"Seat {seat.Index} pays {removal.Cost}g to have a card removed");
        seat.Purchase = Track(Task.Run(() => removal.OnTryPurchaseUnsynchronized(stock, false)));
        return DetectSeatsDecision();
    }

    /// <summary>The seat has nothing more to do in this room. The party leaves once that is true of every seat.</summary>
    private Dictionary<string, object?> SeatLeaveRoom(Seat seat)
    {
        var room = _runState!.CurrentRoom;
        if (room is MerchantRoom or RestSiteRoom or EventRoom or TreasureRoom && !HasPrompt(seat))
        {
            Log($"Seat {seat.Index} is done with the room");
            if (room is TreasureRoom && DecisionOf(seat) != null)
                return SeatPickRelic(seat, null, skip: true);
            seat.DoneWithRoom = true;
        }
        return DetectSeatsDecision();
    }

    // ─── Treasure ───

    private Dictionary<string, object?> TreasureChoiceState(Seat seat)
    {
        var relics = RunManager.Instance.TreasureRoomRelicSynchronizer;
        return new Dictionary<string, object?>
        {
            ["type"] = "decision",
            ["decision"] = "treasure",
            ["context"] = RunContext(),
            // One relic per player. Each seat picks one or skips; a relic two seats want goes to one of them
            // by the game's draw, and the other gets one nobody picked.
            ["relics"] = relics.CurrentRelics!.Select((relic, i) => new Dictionary<string, object?>
            {
                ["index"] = i,
                ["name"] = _loc.Relic(relic.Id.Entry),
                ["description"] = _loc.Bilingual("relics", relic.Id.Entry + ".description"),
            }).ToList(),
            ["picks"] = _seats!.Select(other => relics.GetPlayerVote(other.Player) is { voteReceived: true } vote ? (object?)(vote.index ?? -1) : null).ToList(),
            ["player"] = PlayerSummary(seat.Player),
        };
    }

    private Dictionary<string, object?> SeatPickRelic(Seat seat, Dictionary<string, object?>? args, bool skip)
    {
        var relics = RunManager.Instance.TreasureRoomRelicSynchronizer;
        if (_runState!.CurrentRoom is not TreasureRoom || relics.CurrentRelics == null)
            return Error("There are no relics to pick");
        if (relics.GetPlayerVote(seat.Player).voteReceived)
            return Error($"Seat {seat.Index} has already picked");
        int? index = null;
        if (!skip)
        {
            if (args == null || !args.ContainsKey("relic_index"))
                return Error("pick_relic requires 'relic_index'");
            index = Convert.ToInt32(args["relic_index"]);
            if (index < 0 || index >= relics.CurrentRelics.Count)
                return Error($"Invalid relic index {index}, {relics.CurrentRelics.Count} relics available");
        }

        // The game only says who gets what; handing the relics over is the job of a screen that is absent here.
        List<RelicPickingResult>? awarded = null;
        Action<List<RelicPickingResult>, bool> capture = (results, _) => (awarded ??= new()).AddRange(results);
        relics.RelicsAwarded += capture;
        try
        {
            Log($"Seat {seat.Index} picks treasure relic {index?.ToString() ?? "none"}");
            relics.OnPicked(seat.Player, index, (int)GetField(relics, "_currentRound")!);
            _syncCtx.Pump();
            WaitForActionExecutor();
        }
        finally { relics.RelicsAwarded -= capture; }

        if (awarded != null)
        {
            _treasureResult = new();
            foreach (var result in awarded)
            {
                if (result.relic == null || result.player == null) continue;
                RelicCmd.Obtain(result.relic.ToMutable(), result.player).GetAwaiter().GetResult();
                _treasureResult.Add(new Dictionary<string, object?>
                {
                    ["seat"] = SeatOf(result.player)?.Index,
                    ["relic"] = _loc.Relic(result.relic.Id.Entry),
                    ["how"] = result.type.ToString(),
                });
            }
            _syncCtx.Pump();
            WaitForActionExecutor();
        }
        return DetectSeatsDecision();
    }

    /// <summary>Every seat has picked: open the chest for everyone, then leave.</summary>
    private Dictionary<string, object?>? LeaveTreasure(TreasureRoom treasureRoom)
    {
        var relics = RunManager.Instance.TreasureRoomRelicSynchronizer;
        if (relics.CurrentRelics is { Count: 0 })
            relics.CompleteWithNoRelics();

        if (_treasureOpened)
        {
            LeaveRoom(treasureRoom);
            return null;
        }
        _treasureOpened = true;
        // The chest's gold, and rewards some relics add to it. Those are offered to each player, who may have cards to choose.
        _partyTask = Track(Task.Run(async () =>
        {
            await treasureRoom.DoNormalRewards();
            var here = RunManager.Instance.RunLocationTargetedBuffer.CurrentLocation;
            foreach (var seat in _seats!.Skip(1))
                _net!.Receive(new TreasureChestOpenedMessage { Location = here }, seat.Player.NetId);
            await treasureRoom.DoExtraRewardsIfNeeded();
        }));
        return null;
    }

    // ─── Patches ───

    internal static class SeatPatches
    {
        public static void Install()
        {
            var harmony = new Harmony("sts2headless.seats");
            harmony.Patch(
                AccessTools.Method(typeof(RewardsSetSynchronizer), nameof(RewardsSetSynchronizer.BeginRewardsSet)),
                postfix: new HarmonyMethod(typeof(SeatPatches), nameof(AfterBeginRewardsSet)));
        }

        public static void AfterBeginRewardsSet(RewardsSet set) => LocPatches._bundleSimRef?.OnRewardsOffered(set);
    }
}
