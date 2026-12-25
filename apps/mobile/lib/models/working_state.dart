import 'hub_models.dart';

/// Which rooms HubBot's work belongs to.
extension HubBotWorkingRooms on HubBotInfo {
  /// HubBot as [roomId] should show it: idle there while it works elsewhere.
  HubBotInfo inRoom(String roomId) {
    final rooms = workingRooms;
    if (!isWorking || rooms == null) return this;
    if (!rooms.contains(roomId)) {
      return copyWith(activity: 'idle', activityDetail: '');
    }
    // The detail names the work of one room, HubBot's own before others.
    return rooms.length > 1 && roomId != 'direct:hubbot'
        ? copyWith(activityDetail: '')
        : this;
  }
}

extension PeerWithoutActivity on PeerInfo {
  /// What is still true of a peer when the hub cannot be asked.
  PeerInfo withoutActivity() => copyWith(
    activity: 'idle',
    activityDetail: '',
    hostAgents: {
      for (final entry in hostAgents.entries)
        entry.key: HostAgentMeta(id: entry.value.id, name: entry.value.name),
    },
  );
}
