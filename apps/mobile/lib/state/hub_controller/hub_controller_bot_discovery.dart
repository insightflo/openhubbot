part of '../hub_controller.dart';

extension HubControllerBotDiscoveryExt on HubController {
  /// `null` when there is no hub to ask: the demo, or one that is too old.
  Future<BotDiscovery?> discoverBot({
    String reply = '',
    Map<String, String> answers = const <String, String>{},
    required String lang,
  }) async {
    final c = _client;
    if (c == null || isDemoMode) return null;
    return c.discoverBot(reply: reply, answers: answers, lang: lang);
  }

  Future<({String command, int minutes})> createConnectCommand(
    String peerId, {
    required String lang,
    String adapterKind = 'cli_sse',
    bool again = false,
    bool? reconnect,
  }) {
    final c = _client;
    if (c == null) throw HubApiException('허브에 연결되지 않았습니다.');
    return c.createConnectCommand(
      peerId,
      lang: lang,
      adapterKind: adapterKind,
      again: again,
      reconnect: reconnect,
    );
  }
}
