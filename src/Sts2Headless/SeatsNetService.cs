using MegaCrit.Sts2.Core.Entities.Multiplayer;
using MegaCrit.Sts2.Core.Multiplayer;
using MegaCrit.Sts2.Core.Multiplayer.Game;
using MegaCrit.Sts2.Core.Multiplayer.Quality;
using MegaCrit.Sts2.Core.Multiplayer.Serialization;
using MegaCrit.Sts2.Core.Platform;

namespace Sts2Headless;

/// <summary>
/// The game's network layer for a co-op run whose players all sit in this process.
///
/// It tells the game "this is the host of a multiplayer game", so the game applies its co-op rules:
/// the enemy turn starts only when every player has ended theirs, map moves are voted, and so on.
/// Nothing is sent anywhere. What the game client of another player would have sent to the host,
/// the simulator hands over with <see cref="Receive{T}"/>.
/// </summary>
internal sealed class SeatsNetService : INetGameService
{
    /// <summary>Net id of the first seat: the one the game treats as the local player. Same as single-player.</summary>
    public const ulong FirstSeatNetId = NetSingleplayerGameService.defaultNetId;

    private readonly Dictionary<Type, List<Delegate>> _handlers = new();
    private bool _isLoading;

    public ulong NetId => FirstSeatNetId;
    public bool IsConnected => true;
    public bool IsGameLoading => _isLoading;
    public NetGameType Type => NetGameType.Host;
    public PlatformType Platform => PlatformType.None;
    public PeerVersionInfo LocalVersion { get; } = PeerVersionInfo.LocalDefault();

#pragma warning disable CS0067  // the seats never disconnect
    public event Action<NetErrorInfo>? Disconnected;
#pragma warning restore CS0067

    /// <summary>Net id of the player in the given seat (seat 0 is the first player).</summary>
    public static ulong NetIdOfSeat(int seat) => FirstSeatNetId + (ulong)seat;

    /// <summary>Hand the game a message as if the client of player <paramref name="senderId"/> had sent it.</summary>
    public void Receive<T>(T message, ulong senderId) where T : INetMessage
    {
        if (!_handlers.TryGetValue(typeof(T), out var handlers)) return;
        foreach (var handler in handlers.ToArray())
            ((MessageHandlerDelegate<T>)handler)(message, senderId);
    }

    public void RegisterMessageHandler<T>(MessageHandlerDelegate<T> handler) where T : INetMessage
    {
        if (!_handlers.TryGetValue(typeof(T), out var handlers))
            _handlers[typeof(T)] = handlers = new List<Delegate>();
        handlers.Add(handler);
    }

    public void UnregisterMessageHandler<T>(MessageHandlerDelegate<T> handler) where T : INetMessage
    {
        if (_handlers.TryGetValue(typeof(T), out var handlers)) handlers.Remove(handler);
    }

    /// <summary>What the game, as host, tells every client. Nobody listens on a wire: the simulator does.</summary>
    public event Action<INetMessage>? Sent;

    // There is nobody to send to: every player is simulated here.
    public void SendMessage<T>(T message, ulong playerId) where T : INetMessage { }
    public void SendMessage<T>(T message) where T : INetMessage => Sent?.Invoke(message);

    public void Update() { }
    public void Disconnect(NetError reason, bool now = false) { }
    public ConnectionStats? GetStatsForPeer(ulong peerId) => null;
    public void SetGameLoading(bool isLoading) => _isLoading = isLoading;
    public void SetBufferMessages(bool bufferMessages) { }
    public string? GetRawLobbyIdentifier() => null;
}
